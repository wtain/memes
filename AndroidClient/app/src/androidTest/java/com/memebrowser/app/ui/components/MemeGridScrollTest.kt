package com.memebrowser.app.ui.components

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.memebrowser.app.data.model.Meme
import com.memebrowser.app.ui.theme.MemeBrowserTheme
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/** The grid goes to the image last viewed (#373). Needs a device (CI's emulator). */
@RunWith(AndroidJUnit4::class)
class MemeGridScrollTest {

    @get:Rule
    val compose = createComposeRule()

    private val memes = (1..200).map { Meme(id = "m$it", imageUrl = "/api/images/m$it") }

    @Test
    fun scrollsToTheImageLastViewed() {
        var scrolled = false
        compose.setContent {
            MemeBrowserTheme {
                MemeGrid(
                    items = memes,
                    hasNext = false,
                    isLoadingMore = false,
                    onMemeClick = {},
                    onLoadMore = {},
                    scrollToId = "m200",
                    onScrolled = { scrolled = true },
                )
            }
        }
        compose.waitUntil(5_000) { scrolled }
        compose.onNodeWithTag("meme_cell_m200").assertIsDisplayed()
    }
}
