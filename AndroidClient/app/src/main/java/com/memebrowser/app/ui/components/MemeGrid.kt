package com.memebrowser.app.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.painter.ColorPainter
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.flow.first
import coil.compose.AsyncImage
import com.memebrowser.app.data.api.PLACEHOLDER_BASE_URL
import com.memebrowser.app.data.model.Meme

/** The square thumbnail grid of the meme lists; asks for the next page when the end comes near. */
@Composable
fun MemeGrid(
    items: List<Meme>,
    hasNext: Boolean,
    isLoadingMore: Boolean,
    onMemeClick: (String) -> Unit,
    onLoadMore: () -> Unit,
    minCellSizeDp: Int = 160,
    showFlaggedBadge: Boolean = false,
    /** The image last viewed from this list: scrolled to once, unless it is already visible. */
    scrollToId: String? = null,
    onScrolled: () -> Unit = {}
) {
    val gridState = rememberLazyGridState()

    LaunchedEffect(scrollToId) {
        if (scrollToId == null) return@LaunchedEffect
        val index = items.indexOfFirst { it.id == scrollToId }
        if (index >= 0) {
            val layout = snapshotFlow { gridState.layoutInfo }.first { it.visibleItemsInfo.isNotEmpty() }
            if (layout.visibleItemsInfo.none { it.index == index }) gridState.scrollToItem(index)
        }
        onScrolled()
    }

    LaunchedEffect(gridState) {
        snapshotFlow { gridState.layoutInfo }
            .collect { info ->
                val lastVisible = info.visibleItemsInfo.lastOrNull()?.index ?: return@collect
                if (lastVisible >= info.totalItemsCount - 4 && hasNext && !isLoadingMore) {
                    onLoadMore()
                }
            }
    }

    LazyVerticalGrid(
        columns = GridCells.Adaptive(minSize = minCellSizeDp.dp),
        state = gridState,
        contentPadding = PaddingValues(4.dp),
        horizontalArrangement = Arrangement.spacedBy(2.dp),
        verticalArrangement = Arrangement.spacedBy(2.dp),
        modifier = Modifier.fillMaxSize().testTag("meme_grid")
    ) {
        items(items, key = { it.id }) { meme ->
            MemeGridCell(
                meme = meme,
                showFlaggedBadge = showFlaggedBadge,
                onClick = { onMemeClick(meme.id) },
                modifier = Modifier.testTag("meme_cell_${meme.id}")
            )
        }
        if (isLoadingMore) {
            item(span = { GridItemSpan(maxLineSpan) }) {
                Box(
                    modifier = Modifier.fillMaxWidth().padding(16.dp),
                    contentAlignment = Alignment.Center
                ) {
                    CircularProgressIndicator()
                }
            }
        }
    }
}

@Composable
private fun MemeGridCell(meme: Meme, showFlaggedBadge: Boolean, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val placeholder = ColorPainter(MaterialTheme.colorScheme.surfaceVariant)
    Box(
        modifier = modifier
            .aspectRatio(1f)
            .clip(RoundedCornerShape(4.dp))
            .clickable(onClick = onClick)
    ) {
        AsyncImage(
            model = "$PLACEHOLDER_BASE_URL${meme.imageUrl}",
            contentDescription = meme.originalFileName,
            contentScale = ContentScale.Crop,
            placeholder = placeholder,
            modifier = Modifier.fillMaxSize()
        )
        if (showFlaggedBadge && meme.flagged == true) {
            Box(
                modifier = Modifier
                    .align(Alignment.TopEnd)
                    .padding(4.dp)
                    .background(
                        color = MaterialTheme.colorScheme.error.copy(alpha = 0.85f),
                        shape = RoundedCornerShape(4.dp)
                    )
                    .padding(horizontal = 4.dp, vertical = 2.dp)
            ) {
                Text(
                    text = "flagged",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onError
                )
            }
        }
    }
}
