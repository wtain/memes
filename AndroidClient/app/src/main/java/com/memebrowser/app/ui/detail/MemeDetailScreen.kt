package com.memebrowser.app.ui.detail

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.PagerState
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.SuggestionChip
import androidx.compose.material3.SuggestionChipDefaults
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Block
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.Share
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import coil.compose.AsyncImage
import com.memebrowser.app.data.api.PLACEHOLDER_BASE_URL
import com.memebrowser.app.data.capabilities.FeatureVisibility
import com.memebrowser.app.data.model.Meme
import com.memebrowser.app.data.model.MemeTag
import com.memebrowser.app.ui.results.ResultItem
import com.memebrowser.app.ui.results.ResultList
import com.memebrowser.app.ui.suggestions.SuggestionTexts
import me.saket.telephoto.zoomable.coil.ZoomableAsyncImage
import me.saket.telephoto.zoomable.rememberZoomableImageState
import me.saket.telephoto.zoomable.rememberZoomableState

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MemeDetailScreen(
    memeId: String,
    onBack: () -> Unit,
    resultList: ResultList? = null,
    /** An image of [resultList] is on screen. */
    onViewed: (id: String) -> Unit = {},
    onTagClick: (category: String, value: String) -> Unit = { _, _ -> },
    visibility: FeatureVisibility = FeatureVisibility.ALL,
    viewModel: MemeDetailViewModel = hiltViewModel()
) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    val context = LocalContext.current
    val snackbarHostState = remember { SnackbarHostState() }
    var toolbarVisible by remember { mutableStateOf(true) }
    var showDescriptions by remember { mutableStateOf(false) }

    LaunchedEffect(resultList) {
        resultList?.let(viewModel::attach)
    }
    // The list is told only after a swipe: a list that was never left keeps its place, and new results (a tag) start at
    // the top.
    var swiped by rememberSaveable { mutableStateOf(false) }
    var tagPicked by remember { mutableStateOf(false) }
    LaunchedEffect(state.currentId, state.fromList) {
        if (state.currentId != memeId) swiped = true
        if (state.fromList && swiped && !tagPicked) onViewed(state.currentId)
    }
    LaunchedEffect(state.error) {
        if (state.error != null) {
            snackbarHostState.showSnackbar(state.error!!)
            viewModel.dismissError()
        }
    }
    // D18: the context is fetched only while the contributor actions are visible; losing them closes any sheet (D4).
    LaunchedEffect(visibility.contribute) {
        viewModel.setContributeVisible(visibility.contribute)
    }
    LaunchedEffect(state.contribute.message) {
        val message = state.contribute.message ?: return@LaunchedEffect
        snackbarHostState.showSnackbar(message)
        viewModel.dismissContributeMessage()
    }
    LaunchedEffect(state.saveSuccess) {
        if (state.saveSuccess) {
            snackbarHostState.showSnackbar("Saved to MemesBrowser gallery")
            viewModel.dismissSaveSuccess()
        }
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color.Black)
    ) {
        key(state.listVersion) {
            ImagePager(
                pages = state.pages,
                currentId = state.currentId,
                meme = state.meme,
                onSettled = viewModel::show,
                onClick = { toolbarVisible = !toolbarVisible }
            )
        }
        if (state.isLoading) {
            CircularProgressIndicator(modifier = Modifier.align(Alignment.Center))
        }

        AnimatedVisibility(
            visible = toolbarVisible,
            modifier = Modifier.align(Alignment.TopStart),
            enter = fadeIn(),
            exit = fadeOut()
        ) {
            TopAppBar(
                title = {},
                navigationIcon = {
                    IconButton(onClick = onBack) {
                        Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "Back")
                    }
                },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = Color.Black.copy(alpha = 0.5f)),
            )
        }

        AnimatedVisibility(
            visible = toolbarVisible,
            modifier = Modifier.align(Alignment.BottomCenter),
            enter = slideInVertically { it } + fadeIn(),
            exit = slideOutVertically { it } + fadeOut()
        ) {
            state.meme?.let { meme ->
                // A new image starts its similar and tag strips from the beginning.
                key(meme.id) {
                    BottomActionBar(
                        meme = meme,
                        isSaving = state.isSaving,
                        onSave = { viewModel.saveToGallery(context) },
                        onShare = { viewModel.share(context) },
                        showFlagToggle = visibility.showFlagToggle,
                        onToggleFlagged = { viewModel.toggleFlagged() },
                        similarMemes = state.similarMemes,
                        isLoadingSimilar = state.isLoadingSimilar,
                        similarSource = state.similarSource,
                        onSimilarSourceChange = { viewModel.setSimilarSource(it) },
                        onSimilarMemeClick = viewModel::openSimilar,
                        onTagClick = { category, value ->
                            tagPicked = true
                            onTagClick(category, value)
                        },
                        onInfoClick = { showDescriptions = true },
                        contribute = state.contribute,
                        onSuggestNote = viewModel::openNoteSheet,
                        onSuggestFlag = viewModel::openFlagSheet,
                    )
                }
            }
        }

        if (showDescriptions) {
            DescriptionsBottomSheet(
                descriptions = state.descriptions,
                onDismiss = { showDescriptions = false },
                onFeedback = { promptKey, action -> viewModel.setDescriptionFeedback(promptKey, action) },
                showFeedback = visibility.showDescriptionFeedback
            )
        }

        when (val sheet = state.contribute.sheet) {
            is NoteSheetState -> SuggestNoteSheet(
                state = sheet,
                onTextChange = viewModel::onNoteTextChange,
                onSend = viewModel::sendNote,
                onDismiss = viewModel::closeSheet,
            )
            is FlagSheetState -> SuggestFlagSheet(
                state = sheet,
                onReasonChange = viewModel::onFlagReasonChange,
                onCommentChange = viewModel::onFlagCommentChange,
                onOtherChange = viewModel::onFlagOtherChange,
                onSend = viewModel::sendFlag,
                onDismiss = viewModel::closeSheet,
            )
            null -> Unit
        }

        SnackbarHost(
            hostState = snackbarHostState,
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .navigationBarsPadding()
        )
    }
}

/**
 * The images, one neighbour each side preloaded. A swipe moves on only when the image cannot pan further (telephoto),
 * and an image left behind is unzoomed again. The pager starts at [currentId]; [pages] may grow while it is shown.
 */
@Composable
private fun ImagePager(
    pages: List<ResultItem>,
    currentId: String,
    meme: Meme?,
    onSettled: (id: String) -> Unit,
    onClick: () -> Unit,
) {
    val latestPages by rememberUpdatedState(pages)
    val pagerState = remember {
        PagerState(currentPage = pages.indexOfFirst { it.id == currentId }.coerceAtLeast(0)) { latestPages.size }
    }
    LaunchedEffect(pagerState) {
        snapshotFlow { pagerState.settledPage }.collect { page -> latestPages.getOrNull(page)?.let { onSettled(it.id) } }
    }
    HorizontalPager(
        state = pagerState,
        beyondViewportPageCount = 1,
        key = { latestPages[it].id },
        modifier = Modifier
            .fillMaxSize()
            .testTag("detail_pager")
    ) { page ->
        val item = latestPages[page]
        val zoomableState = rememberZoomableState()
        val shown = pagerState.settledPage == page
        LaunchedEffect(shown) {
            if (!shown) zoomableState.resetZoom()
        }
        ZoomableAsyncImage(
            model = "$PLACEHOLDER_BASE_URL${item.imageUrl}",
            contentDescription = meme?.takeIf { it.id == item.id }?.originalFileName,
            state = rememberZoomableImageState(zoomableState),
            modifier = Modifier.fillMaxSize(),
            onClick = { onClick() }
        )
    }
}

@Composable
private fun BottomActionBar(
    meme: Meme,
    isSaving: Boolean,
    onSave: () -> Unit,
    onShare: () -> Unit,
    showFlagToggle: Boolean,
    onToggleFlagged: () -> Unit,
    similarMemes: List<Meme>,
    isLoadingSimilar: Boolean,
    similarSource: String,
    onSimilarSourceChange: (String) -> Unit,
    onSimilarMemeClick: (id: String) -> Unit,
    onTagClick: (category: String, value: String) -> Unit,
    onInfoClick: () -> Unit,
    contribute: ContributeState = ContributeState(),
    onSuggestNote: () -> Unit = {},
    onSuggestFlag: () -> Unit = {},
) {
    val visibleTags = remember(meme.tags) {
        meme.tags.orEmpty().filter { it.score == null || it.score > 0.3f }
    }

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(Color.Black.copy(alpha = 0.6f))
            .navigationBarsPadding()
            .padding(vertical = 4.dp)
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp),
            horizontalArrangement = Arrangement.spacedBy(6.dp)
        ) {
            FilterChip(
                selected = similarSource == "image",
                onClick = { onSimilarSourceChange("image") },
                label = { Text("Visual", style = MaterialTheme.typography.labelSmall) },
                colors = FilterChipDefaults.filterChipColors(labelColor = Color.White, selectedLabelColor = Color.Black)
            )
            FilterChip(
                selected = similarSource == "description",
                onClick = { onSimilarSourceChange("description") },
                label = { Text("Semantic", style = MaterialTheme.typography.labelSmall) },
                colors = FilterChipDefaults.filterChipColors(labelColor = Color.White, selectedLabelColor = Color.Black)
            )
        }

        when {
            isLoadingSimilar -> LazyRow(
                modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
                horizontalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                item { CircularProgressIndicator(modifier = Modifier.size(24.dp)) }
            }
            similarMemes.isNotEmpty() -> LazyRow(
                modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
                horizontalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                items(similarMemes, key = { it.id }) { similar ->
                    AsyncImage(
                        model = "$PLACEHOLDER_BASE_URL${similar.imageUrl}",
                        contentDescription = similar.originalFileName,
                        contentScale = ContentScale.Crop,
                        modifier = Modifier
                            .size(80.dp)
                            .clip(RoundedCornerShape(4.dp))
                            .clickable { onSimilarMemeClick(similar.id) }
                    )
                }
            }
            else -> Text(
                text = if (similarSource == "description") "No semantic similarity available for this image yet" else "No similar images found",
                style = MaterialTheme.typography.bodySmall,
                color = Color.White.copy(alpha = 0.6f),
                modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp)
            )
        }

        if (visibleTags.isNotEmpty()) {
            TagsRow(tags = visibleTags, onTagClick = onTagClick)
        }

        if (contribute.showActions) {
            ContributeActions(enabled = contribute.actionsEnabled, onSuggestNote = onSuggestNote, onSuggestFlag = onSuggestFlag)
        }

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceEvenly
        ) {
            IconButton(onClick = onSave, enabled = !isSaving) {
                if (isSaving) {
                    CircularProgressIndicator(modifier = Modifier.size(24.dp))
                } else {
                    Icon(Icons.Default.Download, contentDescription = "Save to gallery", tint = Color.White)
                }
            }
            IconButton(onClick = onShare) {
                Icon(Icons.Default.Share, contentDescription = "Share", tint = Color.White)
            }
            if (showFlagToggle) {
                IconButton(onClick = onToggleFlagged) {
                    if (meme.flagged == true) {
                        Icon(
                            Icons.Default.CheckCircle,
                            contentDescription = "Unmark flagged",
                            tint = MaterialTheme.colorScheme.error
                        )
                    } else {
                        Icon(Icons.Default.Block, contentDescription = "Mark flagged", tint = Color.White)
                    }
                }
            }
            IconButton(onClick = onInfoClick) {
                Icon(Icons.Default.Info, contentDescription = "Description", tint = Color.White)
            }
        }
    }
}

/** "Suggest a note" and "Suggest a flag" (prod contributors only); disabled until the meme's context is known. */
@Composable
private fun ContributeActions(enabled: Boolean, onSuggestNote: () -> Unit, onSuggestFlag: () -> Unit) {
    val textColor = if (enabled) Color.White else Color.White.copy(alpha = 0.5f)
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally)
    ) {
        OutlinedButton(onClick = onSuggestNote, enabled = enabled, modifier = Modifier.testTag("suggest_note_button")) {
            Text(SuggestionTexts.SUGGEST_NOTE, color = textColor)
        }
        OutlinedButton(onClick = onSuggestFlag, enabled = enabled, modifier = Modifier.testTag("suggest_flag_button")) {
            Text(SuggestionTexts.SUGGEST_FLAG, color = textColor)
        }
    }
}

@Composable
private fun TagsRow(
    tags: List<MemeTag>,
    onTagClick: (category: String, value: String) -> Unit
) {
    LazyRow(
        modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp)
    ) {
        itemsIndexed(tags, key = { i, tag -> "${i}:${tag.category}:${tag.name}" }) { _, tag ->
            SuggestionChip(
                onClick = { onTagClick(tag.category ?: "tag", tag.name) },
                label = {
                    Text(
                        text = if (tag.source != null) "${tag.name} (${tag.source})" else tag.name,
                        style = MaterialTheme.typography.labelSmall
                    )
                },
                colors = SuggestionChipDefaults.suggestionChipColors(
                    containerColor = Color.White.copy(alpha = 0.15f),
                    labelColor = Color.White
                ),
                border = SuggestionChipDefaults.suggestionChipBorder(
                    enabled = true,
                    borderColor = Color.White.copy(alpha = 0.3f)
                )
            )
        }
    }
}