package com.memebrowser.app.ui.capabilities

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.memebrowser.app.ui.theme.MemeBrowserTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/** A7b D3: the unreachable screen's text and its two exits. */
@RunWith(AndroidJUnit4::class)
class UnreachableScreenComposeTest {

    @get:Rule
    val composeTestRule = createComposeRule()

    @Test
    fun showsTheMessageAndRetriesOrChangesServer() {
        var retries = 0
        var changes = 0
        composeTestRule.setContent {
            MemeBrowserTheme { UnreachableScreen(onRetry = { retries++ }, onChangeServer = { changes++ }) }
        }
        composeTestRule.onNodeWithText("Can't reach the server.").assertIsDisplayed()
        composeTestRule.onNodeWithText("Try again").performClick()
        composeTestRule.onNodeWithText("Change server").performClick()
        assertEquals(1, retries)
        assertEquals(1, changes)
    }
}
