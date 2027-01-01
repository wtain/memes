package com.memebrowser.app.ui.detail

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipeLeft
import androidx.lifecycle.SavedStateHandle
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.memebrowser.app.data.contributions.ContributionsRepository
import com.memebrowser.app.data.repository.EnvironmentRepository
import com.memebrowser.app.data.repository.MemeRepository
import com.memebrowser.app.ui.results.ResultItem
import com.memebrowser.app.ui.results.ResultList
import com.memebrowser.app.ui.results.ResultListState
import com.memebrowser.app.ui.theme.MemeBrowserTheme
import com.memebrowser.app.util.androidFakeMeme
import io.mockk.coEvery
import io.mockk.coVerify
import io.mockk.every
import io.mockk.mockk
import kotlinx.coroutines.flow.flowOf
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class MemeDetailScreenTest {

    @get:Rule
    val composeTestRule = createComposeRule()

    private lateinit var repo: MemeRepository
    private lateinit var envRepo: EnvironmentRepository
    private val contributions: ContributionsRepository = mockk(relaxed = true)
    private lateinit var viewModel: MemeDetailViewModel

    @Before
    fun setup() {
        repo = mockk(relaxed = true)
        envRepo = mockk(relaxed = true)
        every { envRepo.selectedEnvironmentName } returns flowOf("TestCollection")
        coEvery { repo.getMeme("meme-1") } returns Result.success(androidFakeMeme)
        coEvery { repo.getSimilarMemes("meme-1", "image") } returns Result.success(emptyList())
        coEvery { repo.getDescriptions("meme-1") } returns Result.success(emptyList())
        viewModel = MemeDetailViewModel(
            savedStateHandle = SavedStateHandle(mapOf("memeId" to "meme-1")),
            repo = repo,
            envRepo = envRepo,
            contributions = contributions,
        )
    }

    /** The repository calls made for an image the screen moves to. */
    private fun stubImage(id: String) {
        coEvery { repo.getMeme(id) } returns Result.success(androidFakeMeme.copy(id = id))
        coEvery { repo.getSimilarMemes(id, "image") } returns Result.success(emptyList())
        coEvery { repo.getDescriptions(id) } returns Result.success(emptyList())
    }

    private fun setContent(
        onBack: () -> Unit = {},
        resultList: ResultList? = null,
        onViewed: (String) -> Unit = {},
    ) {
        composeTestRule.setContent {
            MemeBrowserTheme {
                MemeDetailScreen(
                    memeId = "meme-1",
                    onBack = onBack,
                    resultList = resultList,
                    onViewed = onViewed,
                    viewModel = viewModel
                )
            }
        }
        composeTestRule.waitForIdle()
    }

    @Test
    fun backButton_isDisplayed() {
        setContent()
        composeTestRule.onNodeWithContentDescription("Back").assertIsDisplayed()
    }

    @Test
    fun backButton_click_invokesCallback() {
        var backPressed = false
        setContent(onBack = { backPressed = true })
        composeTestRule.onNodeWithContentDescription("Back").performClick()
        assertTrue(backPressed)
    }

    @Test
    fun saveButton_isDisplayed() {
        setContent()
        composeTestRule.onNodeWithContentDescription("Save to gallery").assertIsDisplayed()
    }

    @Test
    fun shareButton_isDisplayed() {
        setContent()
        composeTestRule.onNodeWithContentDescription("Share").assertIsDisplayed()
    }

    @Test
    fun flagButton_showsMarkFlagged_whenNotFlagged() {
        setContent()
        composeTestRule.onNodeWithContentDescription("Mark flagged").assertIsDisplayed()
    }

    @Test
    fun flagButton_showsUnmarkFlagged_whenFlagged() {
        coEvery { repo.getMeme("meme-1") } returns Result.success(androidFakeMeme.copy(flagged = true))
        viewModel = MemeDetailViewModel(SavedStateHandle(mapOf("memeId" to "meme-1")), repo, envRepo, contributions)
        setContent()
        composeTestRule.onNodeWithContentDescription("Unmark flagged").assertIsDisplayed()
    }

    @Test
    fun similarThumbnail_click_showsThatImage() {
        val similarMeme = androidFakeMeme.copy(id = "similar-1", originalFileName = "similar.jpg")
        coEvery { repo.getSimilarMemes("meme-1", "image") } returns Result.success(listOf(similarMeme))
        stubImage("similar-1")
        viewModel = MemeDetailViewModel(SavedStateHandle(mapOf("memeId" to "meme-1")), repo, envRepo, contributions)
        setContent()
        composeTestRule.onNodeWithContentDescription("similar.jpg").performClick()
        composeTestRule.waitForIdle()
        assertEquals("similar-1", viewModel.state.value.currentId)
    }

    @Test
    fun swipeLeft_showsTheNextResult() {
        val list = object : ResultList {
            override val results = flowOf(ResultListState(listOf("meme-1", "meme-2").map(ResultItem::of)))
            override fun loadMore() = Unit
        }
        stubImage("meme-2")
        var viewed: String? = null
        setContent(resultList = list, onViewed = { viewed = it })
        composeTestRule.onNodeWithTag("detail_pager").performTouchInput { swipeLeft() }
        composeTestRule.waitForIdle()
        assertEquals("meme-2", viewed)
        coVerify { repo.getMeme("meme-2") }
    }
}