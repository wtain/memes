package com.memebrowser.app.ui

import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.navigation.NavHostController
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.rememberNavController
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Regression for the white screen: Search -> About -> two quick Back taps popped Search too and left an empty NavHost.
 * The taps are issued on the UI thread without waiting for the transition, as a fast finger does.
 */
@RunWith(AndroidJUnit4::class)
class NavGuardsTest {

    @get:Rule
    val composeTestRule = createComposeRule()

    private lateinit var nav: NavHostController

    @Composable
    private fun Host() {
        nav = rememberNavController()
        NavHost(nav, startDestination = "search") {
            composable("search") { Text("search") }
            composable("about") { Text("about") }
        }
    }

    @Test
    fun doubleBackKeepsStartDestination() {
        composeTestRule.setContent { Host() }
        composeTestRule.runOnIdle { nav.safeNavigate("about") }
        composeTestRule.waitForIdle()

        composeTestRule.runOnUiThread {
            nav.safePopBackStack()
            nav.safePopBackStack()
        }
        composeTestRule.waitForIdle()

        assertEquals("search", nav.currentBackStackEntry?.destination?.route)
    }

    @Test
    fun doubleNavigatePushesOnce() {
        composeTestRule.setContent { Host() }
        composeTestRule.waitForIdle()

        composeTestRule.runOnUiThread {
            nav.safeNavigate("about")
            nav.safeNavigate("about")
        }
        composeTestRule.waitForIdle()

        assertEquals("about", nav.currentBackStackEntry?.destination?.route)
        composeTestRule.runOnUiThread { nav.safePopBackStack() }
        composeTestRule.waitForIdle()
        assertEquals("search", nav.currentBackStackEntry?.destination?.route)
    }

    @Test
    fun backOnStartDestinationIsIgnored() {
        composeTestRule.setContent { Host() }
        composeTestRule.waitForIdle()
        composeTestRule.runOnUiThread { nav.safePopBackStack() }
        composeTestRule.waitForIdle()
        assertEquals("search", nav.currentBackStackEntry?.destination?.route)
    }
}
