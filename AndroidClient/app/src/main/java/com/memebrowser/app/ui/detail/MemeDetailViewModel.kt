package com.memebrowser.app.ui.detail

import android.content.Context
import android.util.Log
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.memebrowser.app.data.contributions.ContributionContextView
import com.memebrowser.app.data.contributions.ContributionsRepository
import com.memebrowser.app.data.contributions.Outcome
import com.memebrowser.app.data.contributions.parseMemeId
import com.memebrowser.app.data.model.Meme
import com.memebrowser.app.data.model.ImageDescription
import com.memebrowser.app.data.repository.EnvironmentRepository
import com.memebrowser.app.data.repository.MemeRepository
import com.memebrowser.app.ui.results.ResultItem
import com.memebrowser.app.ui.results.ResultList
import com.memebrowser.app.ui.results.ResultListState
import com.memebrowser.app.ui.suggestions.SuggestionTexts
import com.memebrowser.app.ui.suggestions.messageFor
import com.memebrowser.app.util.detectMimeType
import com.memebrowser.app.util.saveImageToGallery
import com.memebrowser.app.util.shareImage
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import javax.inject.Inject

data class DetailUiState(
    val meme: Meme? = null,
    val isLoading: Boolean = false,
    val isSaving: Boolean = false,
    val error: String? = null,
    val saveSuccess: Boolean = false,
    val similarMemes: List<Meme> = emptyList(),
    val isLoadingSimilar: Boolean = false,
    val similarSource: String = "image",
    val descriptions: List<ImageDescription> = emptyList(),
    val contribute: ContributeState = ContributeState(),
    /** The image shown; the other fields above belong to it. */
    val currentId: String = "",
    /** The images that can be swiped through; only [currentId] when there is no list. */
    val pages: List<ResultItem> = emptyList(),
    /** Bumped when [pages] is replaced rather than extended: the pager then starts again at [currentId]. */
    val listVersion: Int = 0,
    /** [pages] is the list the screen was opened from (not a similar list, not a single image). */
    val fromList: Boolean = false,
)

/** Which hint a suggestion sheet shows above the form (D12). */
enum class SheetHint {
    /** The caller's undecided pending row: sending again replaces it. */
    REPLACES,

    /** The caller's pending row was decided: a new one is reviewed separately. */
    REVIEWED,
}

/** The open suggestion sheet: [NoteSheetState] or [FlagSheetState]. */
sealed interface SuggestSheet

/**
 * The contributor actions of the meme screen (A7b D12, D18). [active] mirrors `FeatureVisibility.contribute`; the
 * [context] is fetched only while active. [hidden] hides the actions for this meme (the meme is gone, or the caller is
 * no longer a contributor: D4). [message] is a one-shot text for the snackbar.
 */
data class ContributeState(
    val active: Boolean = false,
    val hidden: Boolean = false,
    val context: ContributionContextView? = null,
    val sheet: SuggestSheet? = null,
    val message: String? = null,
) {
    val showActions: Boolean get() = active && !hidden

    /** The buttons work once the context is known (which row a send would replace). */
    val actionsEnabled: Boolean get() = showActions && context != null
}

/** How near the end of the loaded list the next page is asked for; the grid uses the same. */
private const val LOAD_MORE_DISTANCE = 4

/** The image screen: shows one image at a time and follows the pager as it moves through [DetailUiState.pages]. */
@HiltViewModel
class MemeDetailViewModel @Inject constructor(
    private val savedStateHandle: SavedStateHandle,
    private val repo: MemeRepository,
    private val envRepo: EnvironmentRepository,
    private val contributions: ContributionsRepository,
) : ViewModel() {
    companion object {
        private const val TAG = "MemeDetailViewModel"
        /** Saved state: this screen already existed, and whether it swipes a similar list. */
        private const val OPENED = "opened"
        private const val SIMILAR_LIST = "similarList"
    }

    private var memeId: String = checkNotNull(savedStateHandle["memeId"])
    /** The search the shown list came from (S6); null from any other entry point and in a similar list. */
    private var searchId: String? = savedStateHandle["searchId"]

    private val _state = MutableStateFlow(
        DetailUiState(
            similarSource = savedStateHandle["source"] ?: "image",
            currentId = memeId,
            pages = listOf(ResultItem.of(memeId)),
        )
    )
    val state: StateFlow<DetailUiState> = _state.asStateFlow()

    private var resultList: ResultList? = null
    private var listResults: ResultListState? = null
    private var listJob: Job? = null
    private var similarListOpened: Boolean = savedStateHandle[SIMILAR_LIST] ?: false
    /**
     * Restored after Android killed the app, on a screen opened from a search: the query is gone, so the list underneath
     * is not that search any more. Its page ids differ even when it is, so it cannot be recognised.
     */
    private val searchListLost = savedStateHandle.get<Boolean>(OPENED) == true && searchId != null

    /** Bumped on every image change; an answer for an earlier image is ignored. */
    private var pageGeneration = 0
    private var pageJobs: Job = SupervisorJob(viewModelScope.coroutineContext[Job])
    private var similarJob: Job? = null

    /** Images whose save is still running; a save goes on after a swipe. */
    private val savingIds = mutableSetOf<String>()

    init {
        savedStateHandle[OPENED] = true
        loadPage()
    }

    /** Follows [list]: its images become the pages, as long as it contains the image shown. */
    fun attach(list: ResultList) {
        if (similarListOpened || searchListLost || list === resultList) return
        resultList = list
        listJob?.cancel()
        listJob = viewModelScope.launch {
            list.results.distinctUntilChanged().collect(::onListResults)
        }
    }

    private fun onListResults(results: ResultListState) {
        listResults = results
        val contains = results.items.any { it.id == memeId }
        if (contains) searchId = results.searchId
        _state.update {
            val replaced = contains != it.fromList
            it.copy(
                pages = if (contains) results.items else listOf(ResultItem.of(memeId)),
                fromList = contains,
                listVersion = if (replaced) it.listVersion + 1 else it.listVersion,
            )
        }
        loadMoreNearEnd()
    }

    private fun loadMoreNearEnd() {
        val results = listResults ?: return
        if (!_state.value.fromList || !results.hasNext) return
        if (results.items.indexOfFirst { it.id == memeId } >= results.items.size - LOAD_MORE_DISTANCE) {
            resultList?.loadMore()
        }
    }

    /** The pager settled on [id]. */
    fun show(id: String) {
        if (id == memeId) return
        memeId = id
        savedStateHandle["memeId"] = id
        pageGeneration++
        pageJobs.cancel()
        pageJobs = SupervisorJob(viewModelScope.coroutineContext[Job])
        val contributeActive = _state.value.contribute.active
        resetContribute(contributeActive, message = _state.value.contribute.message)
        _state.update {
            DetailUiState(
                similarSource = it.similarSource,
                contribute = it.contribute,
                currentId = id,
                pages = it.pages,
                listVersion = it.listVersion,
                fromList = it.fromList,
                isSaving = id in savingIds,
                // Messages not shown yet are kept.
                error = it.error,
                saveSuccess = it.saveSuccess,
            )
        }
        loadPage()
        if (contributeActive) loadContributionContext()
        loadMoreNearEnd()
    }

    /** A similar image was tapped: swiping now moves through the similar list as it is now. */
    fun openSimilar(id: String) {
        val similar = _state.value.similarMemes.map { ResultItem(it.id, it.imageUrl) }
        if (similar.none { it.id == id }) return
        similarListOpened = true
        savedStateHandle[SIMILAR_LIST] = true
        listJob?.cancel()
        resultList = null
        listResults = null
        searchId = null
        savedStateHandle["searchId"] = null
        _state.update { it.copy(pages = similar, fromList = false, listVersion = it.listVersion + 1) }
        show(id)
    }

    private fun loadPage() {
        loadMeme()
        loadSimilar()
        loadDescriptions()
    }

    private fun launchPage(block: suspend (id: String, isCurrent: () -> Boolean) -> Unit): Job {
        val generation = pageGeneration
        val id = memeId
        return CoroutineScope(viewModelScope.coroutineContext + pageJobs).launch {
            block(id) { generation == pageGeneration }
        }
    }

    private fun loadMeme() {
        launchPage { id, isCurrent ->
            _state.update { it.copy(isLoading = true) }
            val result = repo.getMeme(id)
            if (!isCurrent()) return@launchPage
            result
                .onSuccess { meme -> _state.update { it.copy(meme = meme, isLoading = false) } }
                .onFailure { e -> _state.update { it.copy(error = e.message, isLoading = false) } }
        }
    }

    private fun loadSimilar() {
        similarJob?.cancel()
        similarJob = launchPage { id, _ ->
            val source = _state.value.similarSource
            _state.update { it.copy(isLoadingSimilar = true) }
            val result = repo.getSimilarMemes(id, source)
            currentCoroutineContext().ensureActive() // replaced: another image or another source
            result
                .onSuccess { memes ->
                    val deduped = memes.filter { it.id != id }.distinctBy { it.id }
                    _state.update { it.copy(similarMemes = deduped, isLoadingSimilar = false) }
                }
                .onFailure { _state.update { it.copy(similarMemes = emptyList(), isLoadingSimilar = false) } }
        }
    }

    private fun loadDescriptions() {
        launchPage { id, isCurrent ->
            val result = repo.getDescriptions(id)
            if (!isCurrent()) return@launchPage
            result
                .onSuccess { descriptions -> _state.update { it.copy(descriptions = descriptions) } }
                .onFailure { /* silent — supplementary content, matches loadSimilar's failure handling */ }
        }
    }

    fun toggleFlagged() {
        val meme = _state.value.meme ?: return
        val currentlyFlagged = meme.flagged == true
        // Optimistic update
        _state.update { it.copy(meme = meme.copy(flagged = !currentlyFlagged)) }
        viewModelScope.launch {
            val result = if (currentlyFlagged) repo.unmarkFlagged(meme.id) else repo.markFlagged(meme.id)
            result.onFailure { e ->
                // Roll back
                _state.update {
                    it.copy(meme = if (it.meme?.id == meme.id) meme.copy(flagged = currentlyFlagged) else it.meme, error = e.message)
                }
            }
        }
    }

    fun setSimilarSource(source: String) {
        _state.update { it.copy(similarSource = source) }
        savedStateHandle["source"] = source
        loadSimilar()
    }

    fun setDescriptionFeedback(promptKey: String, action: String) {
        val id = memeId
        viewModelScope.launch {
            repo.setDescriptionFeedback(id, promptKey, action)
                .onSuccess { resp ->
                    if (id != memeId) return@onSuccess
                    _state.update { current ->
                        current.copy(
                            descriptions = current.descriptions.map { d ->
                                if (d.promptKey == promptKey) d.copy(feedback = resp.feedback) else d
                            }
                        )
                    }
                }
        }
    }

    fun saveToGallery(context: Context) {
        val meme = _state.value.meme ?: return
        val savedFrom = searchId
        savingIds += meme.id
        _state.update { it.copy(isSaving = true, error = null, saveSuccess = false) }
        viewModelScope.launch {
            val collection = envRepo.selectedEnvironmentName.first()
            repo.downloadImage(meme.id)
                .onSuccess { body ->
                    try {
                        val contentType = body.contentType()?.toString()
                        val contentLength = body.contentLength()
                        Log.d(TAG, "saveToGallery: reading body id=${meme.id} contentType=$contentType contentLength=$contentLength")
                        val bytes = withContext(Dispatchers.IO) { body.bytes() }
                        Log.d(TAG, "saveToGallery: read ${bytes.size} bytes for id=${meme.id}")
                        val (mimeType, ext) = detectMimeType(contentType)
                        val fileName = meme.originalFileName ?: "${meme.id}.$ext"
                        saveImageToGallery(context, bytes, fileName, mimeType, collection)
                        finishSave(meme.id) { it.copy(saveSuccess = true) }
                    } catch (e: Exception) {
                        Log.e(TAG, "saveToGallery: body read/write failed id=${meme.id}", e)
                        finishSave(meme.id) { it.copy(error = "Save failed: ${e.message}") }
                        return@onSuccess
                    }
                    // Best effort: the repository logs a failure; it never changes the save outcome.
                    runCatching { repo.recordSave(meme.id, savedFrom) }
                }
                .onFailure { e ->
                    Log.e(TAG, "saveToGallery: download failed id=${meme.id}", e)
                    finishSave(meme.id) { it.copy(error = "Download failed: ${e.message}") }
                }
        }
    }

    private fun finishSave(id: String, change: (DetailUiState) -> DetailUiState) {
        savingIds -= id
        _state.update { change(it).copy(isSaving = memeId in savingIds) }
    }

    fun share(context: Context) {
        val meme = _state.value.meme ?: return
        viewModelScope.launch {
            repo.downloadImage(meme.id)
                .onSuccess { body ->
                    try {
                        val contentType = body.contentType()?.toString()
                        Log.d(TAG, "share: reading body id=${meme.id} contentType=$contentType contentLength=${body.contentLength()}")
                        val bytes = withContext(Dispatchers.IO) { body.bytes() }
                        val (mimeType, ext) = detectMimeType(contentType)
                        shareImage(context, bytes, meme.id, ext, mimeType)
                    } catch (e: Exception) {
                        Log.e(TAG, "share: body read/send failed id=${meme.id}", e)
                        _state.update { it.copy(error = "Share failed: ${e.message}") }
                    }
                }
                .onFailure { e ->
                    Log.e(TAG, "share: download failed id=${meme.id}", e)
                    _state.update { it.copy(error = "Download failed: ${e.message}") }
                }
        }
    }

    fun dismissError() = _state.update { it.copy(error = null) }
    fun dismissSaveSuccess() = _state.update { it.copy(saveSuccess = false) }

    // --- Contributor actions (A7b Task 4). Nothing below logs: no note text, comment or id in a log line (D19). ---

    /** Bumped whenever [ContributeState.active] changes; a result of an older generation is ignored. */
    private var contributeGeneration = 0
    private var contributeJobs: Job = SupervisorJob(viewModelScope.coroutineContext[Job])

    /**
     * The screen passes `FeatureVisibility.contribute`. Turning on fetches the context (only then: on dev nothing is
     * fetched, D18); turning off (sign-out, demotion, environment switch) closes any sheet and forgets the context.
     */
    fun setContributeVisible(visible: Boolean) {
        if (_state.value.contribute.active == visible) return
        resetContribute(visible)
        if (visible) loadContributionContext()
    }

    private fun resetContribute(active: Boolean, message: String? = null) {
        contributeGeneration++
        contributeJobs.cancel()
        contributeJobs = SupervisorJob(viewModelScope.coroutineContext[Job])
        _state.update { it.copy(contribute = ContributeState(active = active, message = message)) }
    }

    private fun loadContributionContext() {
        val id = memeId
        launchContribute { gen ->
            val outcome = contributions.context(id)
            if (gen != contributeGeneration) return@launchContribute
            when (outcome) {
                is Outcome.Ok -> updateContribute { it.copy(context = outcome.value) }
                // The meme is gone, or the caller lost the role (the repository reloaded the capabilities).
                Outcome.NotAllowed -> updateContribute { it.copy(hidden = true, context = null, sheet = null) }
                is Outcome.Refused ->
                    if (outcome.code == Outcome.NOT_FOUND) updateContribute { it.copy(hidden = true, context = null, sheet = null) }
                // Otherwise the buttons are disabled until the context is known again: after a send the old context
                // no longer says which row a new send would replace (like the web ContributeBar).
                else -> updateContribute { it.copy(context = null) }
            }
        }
    }

    /** True while the open sheet's send is in flight: the sheet can be neither closed nor replaced (no second send). */
    private val ContributeState.sending: Boolean
        get() = (sheet as? NoteSheetState)?.sending == true || (sheet as? FlagSheetState)?.sending == true

    fun openNoteSheet() {
        val c = _state.value.contribute
        val context = c.context ?: return
        if (!c.actionsEnabled || c.sending) return
        updateContribute { it.copy(sheet = NoteSheetState.from(context), message = null) }
    }

    fun openFlagSheet() {
        val c = _state.value.contribute
        val context = c.context ?: return
        if (!c.actionsEnabled || c.sending) return
        updateContribute { it.copy(sheet = FlagSheetState.from(context), message = null) }
    }

    /** Ignored while a send is in flight, so its answer (a refusal or a network error) always reaches the open sheet. */
    fun closeSheet() = updateContribute { if (it.sending) it else it.copy(sheet = null) }

    fun dismissContributeMessage() = updateContribute { it.copy(message = null) }

    fun onNoteTextChange(text: String) = updateNote { it.copy(text = text, error = null) }

    fun onFlagReasonChange(reason: String) = updateFlag { it.copy(reason = reason, error = null) }

    fun onFlagCommentChange(comment: String) = updateFlag { it.copy(comment = comment, error = null) }

    fun onFlagOtherChange(other: String) = updateFlag { it.copy(otherMeme = other, error = null) }

    fun sendNote() {
        val sheet = _state.value.contribute.sheet as? NoteSheetState ?: return
        if (!sheet.canSend) return
        updateNote { it.copy(sending = true, error = null) }
        val id = memeId
        launchContribute { gen ->
            val outcome = contributions.suggestNote(id, sheet.text)
            if (gen != contributeGeneration) return@launchContribute
            onSent(outcome) { message ->
                updateContribute { c ->
                    (c.sheet as? NoteSheetState)?.let { c.copy(sheet = it.copy(sending = false, error = message)) } ?: c.copy(message = message)
                }
            }
        }
    }

    fun sendFlag() {
        val sheet = _state.value.contribute.sheet as? FlagSheetState ?: return
        if (!sheet.canSend) return
        val reason = sheet.reason ?: return
        val duplicateOf = if (reason == SuggestionTexts.REASON_DUPLICATE) {
            // D15: an address or id that does not read as a meme id is refused here; nothing is sent.
            parseMemeId(sheet.otherMeme) ?: run {
                updateFlag { it.copy(error = SuggestionTexts.BAD_ADDRESS) }
                return
            }
        } else {
            null
        }
        val comment = sheet.comment.trim().takeIf { it.isNotEmpty() }
        updateFlag { it.copy(sending = true, error = null) }
        val id = memeId
        launchContribute { gen ->
            val outcome = contributions.suggestFlag(id, reason, comment, duplicateOf)
            if (gen != contributeGeneration) return@launchContribute
            onSent(outcome) { message ->
                updateContribute { c ->
                    (c.sheet as? FlagSheetState)?.let { c.copy(sheet = it.copy(sending = false, error = message)) } ?: c.copy(message = message)
                }
            }
        }
    }

    /**
     * What a send came to; [keepSheet] shows a refusal or a network error in the sheet, which keeps the draft (and, should
     * the sheet be gone, as the snackbar message: a late failure is never lost).
     */
    private fun onSent(outcome: Outcome<*>, keepSheet: (String) -> Unit) {
        when (outcome) {
            is Outcome.Ok -> {
                updateContribute { it.copy(sheet = null, message = SuggestionTexts.SENT) }
                loadContributionContext()
            }
            // D4: below contributor. The repository reloaded the capabilities; the actions go away now.
            Outcome.NotAllowed ->
                updateContribute { it.copy(sheet = null, hidden = true, context = null, message = messageFor(outcome)) }
            // The token is gone (the interceptor cleared it); the capabilities follow and turn the actions off.
            Outcome.SignedOut -> updateContribute { it.copy(sheet = null, message = messageFor(outcome)) }
            else -> keepSheet(messageFor(outcome))
        }
    }

    private fun updateContribute(change: (ContributeState) -> ContributeState) =
        _state.update { it.copy(contribute = change(it.contribute)) }

    private fun updateNote(change: (NoteSheetState) -> NoteSheetState) = updateContribute { c ->
        (c.sheet as? NoteSheetState)?.let { c.copy(sheet = change(it)) } ?: c
    }

    private fun updateFlag(change: (FlagSheetState) -> FlagSheetState) = updateContribute { c ->
        (c.sheet as? FlagSheetState)?.let { c.copy(sheet = change(it)) } ?: c
    }

    private fun launchContribute(block: suspend (generation: Int) -> Unit) {
        val gen = contributeGeneration
        CoroutineScope(viewModelScope.coroutineContext + contributeJobs).launch { block(gen) }
    }
}