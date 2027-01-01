package com.memebrowser.app.ui.search

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.lifecycle.SavedStateHandle
import com.memebrowser.app.data.model.BackendEnvironment
import com.memebrowser.app.data.repository.EnvironmentRepository
import com.memebrowser.app.data.repository.EnvironmentWithSelection
import com.memebrowser.app.data.repository.MemeRepository
import com.memebrowser.app.data.settings.AppSettingsStore
import com.memebrowser.app.ui.theme.MemeBrowserTheme
import com.memebrowser.app.util.androidFakeSearchResponse
import io.mockk.coEvery
import io.mockk.every
import io.mockk.mockk
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.flowOf
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class SearchScreenTest {

    @get:Rule
    val composeTestRule = createComposeRule()

    private lateinit var repo: MemeRepository
    private lateinit var envRepo: EnvironmentRepository
    private lateinit var settings: AppSettingsStore
    private lateinit var viewModel: SearchViewModel

    @Before
    fun setup() {
        repo = mockk(relaxed = true)
        envRepo = mockk(relaxed = true)
        every { envRepo.selectedEnvironmentId } returns MutableStateFlow("env-1")
        every { envRepo.environmentsWithSelection } returns flowOf(
            listOf(EnvironmentWithSelection(BackendEnvironment("env-1", "Env", "http://env.example", false), true))
        )
        settings = mockk(relaxed = true)
        every { settings.resultsPerPage } returns flowOf(20)
        every { settings.gridMinSizeDp } returns flowOf(160)
        coEvery { repo.search(any(), any(), any(), any()) } returns Result.success(androidFakeSearchResponse)
        coEvery { repo.healthCheck(any()) } returns Result.success(Unit)
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)
    }

    private fun setContent(
        onMemeClick: (memeId: String, searchId: String?) -> Unit = { _, _ -> },
        onEnvironmentsClick: () -> Unit = {}
    ) {
        composeTestRule.setContent {
            MemeBrowserTheme {
                SearchScreen(
                    onMemeClick = onMemeClick,
                    onEnvironmentsClick = onEnvironmentsClick,
                    onFlaggedClick = {},
                    viewModel = viewModel
                )
            }
        }
        composeTestRule.waitForIdle()
    }

    @Test
    fun searchBar_isDisplayed() {
        setContent()
        composeTestRule.onNodeWithText("Search memes…").assertIsDisplayed()
    }

    @Test
    fun menuButton_isDisplayed() {
        setContent()
        composeTestRule.onNodeWithContentDescription("Open menu").assertIsDisplayed()
    }

    @Test
    fun environmentsItem_click_invokesCallback() {
        var clicked = false
        setContent(onEnvironmentsClick = { clicked = true })
        composeTestRule.onNodeWithContentDescription("Open menu").performClick()
        composeTestRule.waitForIdle()
        composeTestRule.onNodeWithText("Environments").performClick()
        assertTrue(clicked)
    }

    @Test
    fun memeGrid_isDisplayedAfterLoad() {
        setContent()
        composeTestRule.waitUntil(timeoutMillis = 5_000) {
            composeTestRule.onAllNodes(androidx.compose.ui.test.hasTestTag("meme_grid"))
                .fetchSemanticsNodes().isNotEmpty()
        }
        composeTestRule.onNodeWithTag("meme_grid").assertIsDisplayed()
    }

    @Test
    fun flaggedMeme_showsFlaggedBadge() {
        setContent()
        composeTestRule.waitUntil(timeoutMillis = 5_000) {
            composeTestRule.onAllNodes(androidx.compose.ui.test.hasText("flagged"))
                .fetchSemanticsNodes().isNotEmpty()
        }
        composeTestRule.onNodeWithText("flagged").assertIsDisplayed()
    }

    @Test
    fun memeCell_click_invokesCallback() {
        var clickedId = ""
        setContent(onMemeClick = { memeId, _ -> clickedId = memeId })
        composeTestRule.waitUntil(timeoutMillis = 5_000) {
            composeTestRule.onAllNodes(androidx.compose.ui.test.hasTestTag("meme_cell_meme-1"))
                .fetchSemanticsNodes().isNotEmpty()
        }
        composeTestRule.onNodeWithTag("meme_cell_meme-1").performClick()
        assertTrue(clickedId == "meme-1")
    }

    @Test
    fun searchInput_updatesQuery() {
        setContent()
        composeTestRule.onNodeWithText("Search memes…").performTextInput("cats")
        composeTestRule.waitForIdle()
        composeTestRule.onNodeWithText("cats").assertIsDisplayed()
    }
}