package com.memebrowser.app.ui.results

import com.memebrowser.app.ui.flagged.FlaggedUiState
import com.memebrowser.app.ui.flagged.FlaggedViewModel
import com.memebrowser.app.ui.recommendations.RecommendationsUiState
import com.memebrowser.app.ui.recommendations.RecommendationsViewModel
import com.memebrowser.app.ui.search.SearchUiState
import com.memebrowser.app.ui.search.SearchViewModel
import com.memebrowser.app.ui.suggestions.MySuggestionsUiState
import com.memebrowser.app.ui.suggestions.MySuggestionsViewModel
import com.memebrowser.app.ui.suggestions.SuggestionRow
import com.memebrowser.app.util.fakeMeme
import io.mockk.every
import io.mockk.mockk
import io.mockk.verify
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Test

class ResultListTest {

    private val memes = listOf(fakeMeme.copy(id = "a"), fakeMeme.copy(id = "b"), fakeMeme.copy(id = "a"))

    private fun row(id: String, imageId: String?) =
        SuggestionRow(id, "Note", imageId, emptyList(), "Waiting", null, false, false)

    @Test
    fun `search keeps the order, shows each image once and carries the search id`() = runTest {
        val vm = mockk<SearchViewModel>(relaxed = true)
        every { vm.state } returns MutableStateFlow(SearchUiState(items = memes, hasNext = true, searchId = "s1", nextCursor = "n"))

        val results = vm.asResultList().results.first()

        assertEquals(listOf("a", "b"), results.items.map { it.id })
        assertEquals(fakeMeme.imageUrl, results.items.first().imageUrl)
        assertEquals(true, results.hasNext)
        assertEquals("s1", results.searchId)
        assertEquals("n", results.cursor)
        vm.asResultList().loadMore()
        verify { vm.loadMore() }
    }

    @Test
    fun `recommendations and flagged load more through their view model`() = runTest {
        val recommendations = mockk<RecommendationsViewModel>(relaxed = true)
        every { recommendations.state } returns
            MutableStateFlow(RecommendationsUiState(items = memes, hasNext = true, nextCursor = "r"))
        val flagged = mockk<FlaggedViewModel>(relaxed = true)
        every { flagged.state } returns MutableStateFlow(FlaggedUiState(items = memes, hasNext = true, nextCursor = "f"))

        assertEquals(listOf("a", "b"), recommendations.asResultList().results.first().items.map { it.id })
        assertEquals(true, recommendations.asResultList().results.first().hasNext)
        assertEquals("r", recommendations.asResultList().results.first().cursor)
        assertEquals(true, flagged.asResultList().results.first().hasNext)
        assertEquals("f", flagged.asResultList().results.first().cursor)
        recommendations.asResultList().loadMore()
        flagged.asResultList().loadMore()

        verify { recommendations.loadMore() }
        verify { flagged.loadMore() }
    }

    @Test
    fun `suggestions skip rows without an image and show each image once`() = runTest {
        val vm = mockk<MySuggestionsViewModel>(relaxed = true)
        val rows = listOf(row("1", "a"), row("2", null), row("3", "b"), row("4", "a"))
        every { vm.state } returns MutableStateFlow(MySuggestionsUiState(signedIn = true, rows = rows, nextCursor = "c"))

        val list = vm.asResultList()
        val results = list.results.first()
        list.loadMore()

        assertEquals(listOf(ResultItem("a", "/api/images/a"), ResultItem("b", "/api/images/b")), results.items)
        assertEquals(true, results.hasNext)
        assertEquals("c", results.cursor)
        verify { vm.showMore() }
    }
}
