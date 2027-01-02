package com.memebrowser.app.ui.results

import kotlinx.coroutines.flow.Flow

/** One image of a result list; [imageUrl] is the relative path the API returns. */
data class ResultItem(val id: String, val imageUrl: String) {
    companion object {
        fun of(id: String) = ResultItem(id, "/api/images/$id")
    }
}

data class ResultListState(
    val items: List<ResultItem> = emptyList(),
    val hasNext: Boolean = false,
    /** Id of the search this list came from, sent with a save; null for every other list. */
    val searchId: String? = null,
    /** Where the next page starts: a page that adds no new image still changes the state, so the next one can be asked for. */
    val cursor: String? = null,
)

/** The list the image screen was opened from, as it swipes through it. The list's own view model does the paging. */
interface ResultList {
    val results: Flow<ResultListState>

    fun loadMore()
}
