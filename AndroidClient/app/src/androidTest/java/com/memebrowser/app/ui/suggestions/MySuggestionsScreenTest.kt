package com.memebrowser.app.ui.suggestions

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.memebrowser.app.ui.theme.MemeBrowserTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/** "My suggestions" content (A7b Task 4). Needs a device (CI's emulator). */
@RunWith(AndroidJUnit4::class)
class MySuggestionsScreenTest {

    @get:Rule
    val compose = createComposeRule()

    private val waiting = SuggestionRow("n1", "Note", null, listOf("<b>plain</b> https://x.example"), "Waiting", null, false, true)
    private val accepted = SuggestionRow("f1", "Flag", null, listOf("Flag: Offensive"), "Accepted", "Thanks", true, false)

    @Test
    fun rowsShowStateHintsAndWithdraw() {
        var withdrawn: String? = null
        compose.setContent {
            MemeBrowserTheme {
                MySuggestionsContent(
                    available = true,
                    state = MySuggestionsUiState(signedIn = true, rows = listOf(waiting, accepted)),
                    actions = MySuggestionsActions(onWithdraw = { withdrawn = it }),
                )
            }
        }
        compose.onNodeWithText("<b>plain</b> https://x.example").assertIsDisplayed()
        compose.onNodeWithText("Waiting").assertIsDisplayed()
        compose.onNodeWithText("It may already be under review.").assertIsDisplayed()
        compose.onNodeWithText("Accepted").assertIsDisplayed()
        compose.onNodeWithText("Comment from the reviewer:").assertIsDisplayed()
        compose.onNodeWithText("The meme will leave the site with a later update.").assertIsDisplayed()
        compose.onNodeWithTag("withdraw_f1").assertDoesNotExist()
        compose.onNodeWithTag("withdraw_n1").performClick()
        assertEquals("n1", withdrawn)
    }

    @Test
    fun showMoreOnlyWithACursor() {
        var more = 0
        compose.setContent {
            MemeBrowserTheme {
                MySuggestionsContent(
                    available = true,
                    state = MySuggestionsUiState(signedIn = true, rows = listOf(waiting), nextCursor = "c"),
                    actions = MySuggestionsActions(onShowMore = { more++ }),
                )
            }
        }
        compose.onNodeWithText("Show more").performClick()
        assertEquals(1, more)
    }

    @Test
    fun scrollsToTheImageLastViewed() {
        val rows = (1..30).map {
            SuggestionRow("n$it", "Note", "image$it", listOf("line $it"), "Waiting", null, false, false)
        }
        var scrolled = false
        compose.setContent {
            MemeBrowserTheme {
                MySuggestionsContent(
                    available = true,
                    state = MySuggestionsUiState(signedIn = true, rows = rows),
                    actions = MySuggestionsActions(),
                    scrollToId = "image30",
                    onScrolled = { scrolled = true },
                )
            }
        }
        compose.waitUntil(5_000) { scrolled }
        compose.onNodeWithText("line 30").assertIsDisplayed()
    }

    @Test
    fun hiddenEntryShowsNoList() {
        compose.setContent {
            MemeBrowserTheme {
                MySuggestionsContent(
                    available = false,
                    state = MySuggestionsUiState(signedIn = true, rows = listOf(waiting)),
                    actions = MySuggestionsActions(),
                )
            }
        }
        compose.onNodeWithTag("suggestions_unavailable").assertIsDisplayed()
        compose.onNodeWithText("Waiting").assertDoesNotExist()
    }
}
