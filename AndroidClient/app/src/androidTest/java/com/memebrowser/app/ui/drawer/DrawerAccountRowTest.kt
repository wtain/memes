package com.memebrowser.app.ui.drawer

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.memebrowser.app.ui.settings.AccountRow
import com.memebrowser.app.ui.theme.MemeBrowserTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/** A7b D17: the drawer's account row for signed in, signed out and a built-in dev environment. */
@RunWith(AndroidJUnit4::class)
class DrawerAccountRowTest {

    @get:Rule
    val composeTestRule = createComposeRule()

    private var signIns = 0
    private var signOuts = 0

    private fun show(account: AccountRow) {
        composeTestRule.setContent {
            MemeBrowserTheme {
                DrawerAccountRow(account = account, onSignIn = { signIns++ }, onSignOut = { signOuts++ })
            }
        }
    }

    @Test
    fun signedInShowsNameRoleAndSignOut() {
        show(AccountRow.SignedIn("Signed in as Ann Lee (contributor)"))
        composeTestRule.onNodeWithText("Signed in as Ann Lee (contributor)").assertIsDisplayed()
        composeTestRule.onNodeWithText("Sign out").performClick()
        assertEquals(1, signOuts)
    }

    @Test
    fun signedOutShowsSignIn() {
        show(AccountRow.SignIn)
        composeTestRule.onNodeWithText("Not signed in").assertIsDisplayed()
        composeTestRule.onNodeWithText("Sign in").performClick()
        assertEquals(1, signIns)
    }

    @Test
    fun builtInDevEnvironmentShowsNothing() {
        show(AccountRow.Hidden)
        composeTestRule.onNodeWithTag("drawer_account_row").assertDoesNotExist()
    }
}
