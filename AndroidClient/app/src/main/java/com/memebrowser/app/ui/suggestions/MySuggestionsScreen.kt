package com.memebrowser.app.ui.suggestions

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import coil.compose.AsyncImage
import com.memebrowser.app.data.api.PLACEHOLDER_BASE_URL
import com.memebrowser.app.ui.theme.MemeBrowserTheme
import kotlinx.coroutines.flow.first

/** What the list rows can do; stateless content reports through it. */
data class MySuggestionsActions(
    val onBack: () -> Unit = {},
    val onMemeClick: (String) -> Unit = {},
    val onWithdraw: (String) -> Unit = {},
    val onShowMore: () -> Unit = {},
    val onRetry: () -> Unit = {},
)

/**
 * "My suggestions" (A7b D12). Shown only while [available] (`FeatureVisibility.showMySuggestions`); the ViewModel drops
 * the list itself when the caller signs out or the environment changes (D1). Every server text is a plain [Text].
 */
@Composable
fun MySuggestionsScreen(
    available: Boolean,
    onBack: () -> Unit,
    onMemeClick: (String) -> Unit,
    scrollToId: String? = null,
    onScrolled: () -> Unit = {},
    viewModel: MySuggestionsViewModel = hiltViewModel(),
) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    MySuggestionsContent(
        available = available,
        state = state,
        actions = MySuggestionsActions(
            onBack = onBack,
            onMemeClick = onMemeClick,
            onWithdraw = viewModel::withdraw,
            onShowMore = viewModel::showMore,
            onRetry = viewModel::retry,
        ),
        scrollToId = scrollToId,
        onScrolled = onScrolled,
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MySuggestionsContent(
    available: Boolean,
    state: MySuggestionsUiState,
    actions: MySuggestionsActions,
    scrollToId: String? = null,
    onScrolled: () -> Unit = {},
) {
    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(SuggestionTexts.MY_SUGGESTIONS) },
                navigationIcon = {
                    IconButton(onClick = actions.onBack) {
                        Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "Back")
                    }
                },
            )
        },
    ) { padding ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding),
        ) {
            when {
                !available || !state.signedIn -> CenterText(SuggestionTexts.UNAVAILABLE, "suggestions_unavailable")
                state.loading && state.rows.isEmpty() ->
                    CircularProgressIndicator(modifier = Modifier.align(Alignment.Center))
                state.loadFailed -> Column(
                    modifier = Modifier
                        .align(Alignment.Center)
                        .padding(24.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Text(state.error ?: SuggestionTexts.GENERIC, modifier = Modifier.testTag("suggestions_error"))
                    Button(onClick = actions.onRetry) { Text(SuggestionTexts.TRY_AGAIN) }
                }
                state.rows.isEmpty() -> CenterText(SuggestionTexts.EMPTY, "suggestions_empty")
                else -> SuggestionList(state, actions, scrollToId, onScrolled)
            }
        }
    }
}

@Composable
private fun CenterText(text: String, tag: String) {
    Box(
        modifier = Modifier
            .fillMaxSize()
            .padding(24.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(text, style = MaterialTheme.typography.bodyLarge, modifier = Modifier.testTag(tag))
    }
}

@Composable
private fun SuggestionList(
    state: MySuggestionsUiState,
    actions: MySuggestionsActions,
    scrollToId: String?,
    onScrolled: () -> Unit,
) {
    val listState = rememberLazyListState()
    LaunchedEffect(scrollToId) {
        if (scrollToId == null) return@LaunchedEffect
        val row = state.rows.indexOfFirst { it.imageId == scrollToId }
        if (row >= 0) {
            // The error text, when shown, is the first item.
            val index = row + if (state.error != null) 1 else 0
            val layout = snapshotFlow { listState.layoutInfo }.first { it.visibleItemsInfo.isNotEmpty() }
            if (layout.visibleItemsInfo.none { it.index == index }) listState.scrollToItem(index)
        }
        onScrolled()
    }
    LazyColumn(
        state = listState,
        modifier = Modifier
            .fillMaxSize()
            .testTag("suggestions_list"),
        contentPadding = PaddingValues(12.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        state.error?.let { error ->
            item(key = "error") {
                Text(
                    error,
                    color = MaterialTheme.colorScheme.error,
                    modifier = Modifier
                        .semantics { liveRegion = LiveRegionMode.Polite }
                        .testTag("suggestions_error"),
                )
            }
        }
        items(state.rows, key = { it.id }) { row ->
            SuggestionCard(row, busy = state.busy, actions = actions)
        }
        if (state.hasMore) {
            item(key = "more") {
                Box(modifier = Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                    if (state.loadingMore) {
                        CircularProgressIndicator(modifier = Modifier.size(24.dp))
                    } else {
                        OutlinedButton(
                            onClick = actions.onShowMore,
                            enabled = !state.busy,
                            modifier = Modifier.testTag("suggestions_more"),
                        ) {
                            Text(SuggestionTexts.SHOW_MORE)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun SuggestionCard(row: SuggestionRow, busy: Boolean, actions: MySuggestionsActions) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Row(modifier = Modifier.padding(12.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            row.imageId?.let { imageId ->
                AsyncImage(
                    model = "$PLACEHOLDER_BASE_URL/api/images/$imageId",
                    contentDescription = null,
                    contentScale = ContentScale.Crop,
                    modifier = Modifier
                        .size(72.dp)
                        .clip(RoundedCornerShape(4.dp))
                        .clickable(onClickLabel = "Open meme", role = Role.Button) { actions.onMemeClick(imageId) },
                )
            }
            Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(row.kindLabel, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    // A chip with the state as its text: the state never depends on colour alone.
                    AssistChip(onClick = {}, enabled = false, label = { Text(row.stateLabel) })
                }
                // Untrusted server text: plain Text only, never a link or HTML.
                row.lines.forEachIndexed { index, line ->
                    Text(
                        line,
                        style = if (index == 0) MaterialTheme.typography.bodyMedium else MaterialTheme.typography.bodySmall,
                    )
                }
                row.reviewerComment?.let { comment ->
                    Text(SuggestionTexts.REVIEWER_COMMENT, style = MaterialTheme.typography.labelSmall)
                    Text(comment, style = MaterialTheme.typography.bodySmall)
                }
                if (row.acceptedFlagHint) {
                    Text(SuggestionTexts.ACCEPTED_FLAG_HINT, style = MaterialTheme.typography.bodySmall)
                }
                if (row.canWithdraw) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        TextButton(
                            onClick = { actions.onWithdraw(row.id) },
                            enabled = !busy,
                            modifier = Modifier.testTag("withdraw_${row.id}"),
                        ) { Text(SuggestionTexts.WITHDRAW) }
                        Text(
                            SuggestionTexts.WITHDRAW_HINT,
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
        }
    }
}

private val previewRows = listOf(
    SuggestionRow("1", "Note", null, listOf("A cat that refuses to move."), "Waiting", null, false, true),
    SuggestionRow("2", "Flag", null, listOf("Flag: Duplicate of another meme", "Same one"), "Accepted", "Thanks", true, false),
    SuggestionRow("3", "Upload", null, listOf("IMG_0001.jpg", "1.5 MB"), "Reviewed", null, false, false),
)

@Preview(showBackground = true)
@Composable
private fun MySuggestionsListPreview() {
    MemeBrowserTheme {
        MySuggestionsContent(
            available = true,
            state = MySuggestionsUiState(signedIn = true, rows = previewRows, nextCursor = "next"),
            actions = MySuggestionsActions(),
        )
    }
}

@Preview(showBackground = true)
@Composable
private fun MySuggestionsEmptyPreview() {
    MemeBrowserTheme {
        MySuggestionsContent(available = true, state = MySuggestionsUiState(signedIn = true), actions = MySuggestionsActions())
    }
}
