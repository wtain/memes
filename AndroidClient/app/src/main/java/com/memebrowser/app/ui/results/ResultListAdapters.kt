package com.memebrowser.app.ui.results

import com.memebrowser.app.data.model.Meme
import com.memebrowser.app.ui.flagged.FlaggedViewModel
import com.memebrowser.app.ui.recommendations.RecommendationsViewModel
import com.memebrowser.app.ui.search.SearchViewModel
import com.memebrowser.app.ui.suggestions.MySuggestionsViewModel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map

private fun resultList(results: Flow<ResultListState>, more: () -> Unit): ResultList = object : ResultList {
    override val results = results
    override fun loadMore() = more()
}

private fun List<Meme>.toResultItems() = map { ResultItem(it.id, it.imageUrl) }.distinctBy { it.id }

fun SearchViewModel.asResultList(): ResultList =
    resultList(state.map { ResultListState(it.items.toResultItems(), it.hasNext, it.searchId, it.nextCursor) }, ::loadMore)

fun RecommendationsViewModel.asResultList(): ResultList =
    resultList(state.map { ResultListState(it.items.toResultItems(), it.hasNext, cursor = it.nextCursor) }, ::loadMore)

fun FlaggedViewModel.asResultList(): ResultList =
    resultList(state.map { ResultListState(it.items.toResultItems(), it.hasNext, cursor = it.nextCursor) }, ::loadMore)

/** Each image once, at its first row; rows without an image are skipped. */
fun MySuggestionsViewModel.asResultList(): ResultList =
    resultList(
        state.map { s ->
            ResultListState(
                items = s.rows.mapNotNull { it.imageId }.distinct().map(ResultItem::of),
                hasNext = s.hasMore,
                cursor = s.nextCursor,
            )
        },
        ::showMore,
    )
