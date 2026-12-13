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
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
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

@HiltViewModel
class MemeDetailViewModel @Inject constructor(
    savedStateHandle: SavedStateHandle,
    private val repo: MemeRepository,
    private val envRepo: EnvironmentRepository,
    private val contributions: ContributionsRepository,
) : ViewModel() {
    companion object {
        private const val TAG = "MemeDetailViewModel"
    }


    private val memeId: String = checkNotNull(savedStateHandle["memeId"])
    private val initialSimilarSource: String = savedStateHandle["source"] ?: "image"
    /** The search list this screen was opened from (S6); null from any other entry point. */
    private val searchId: String? = savedStateHandle["searchId"]

    private val _state = MutableStateFlow(DetailUiState(similarSource = initialSimilarSource))
    val state: StateFlow<DetailUiState> = _state.asStateFlow()

    init {
        loadMeme()
        loadSimilar()
        loadDescriptions()
    }

    private fun loadMeme() {
        viewModelScope.launch {
            _state.update { it.copy(isLoading = true, error = null) }
            repo.getMeme(memeId)
                .onSuccess { meme -> _state.update { it.copy(meme = meme, isLoading = false) } }
                .onFailure { e -> _state.update { it.copy(error = e.message, isLoading = false) } }
        }
    }

    private fun loadSimilar() {
        viewModelScope.launch {
            val source = _state.value.similarSource
            _state.update { it.copy(isLoadingSimilar = true) }
            repo.getSimilarMemes(memeId, source)
                .onSuccess { memes ->
                    val deduped = memes.filter { it.id != memeId }.distinctBy { it.id }
                    _state.update { it.copy(similarMemes = deduped, isLoadingSimilar = false) }
                }
                .onFailure { _state.update { it.copy(similarMemes = emptyList(), isLoadingSimilar = false) } }
        }
    }

    private fun loadDescriptions() {
        viewModelScope.launch {
            repo.getDescriptions(memeId)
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
                _state.update { it.copy(meme = meme.copy(flagged = currentlyFlagged), error = e.message) }
            }
        }
    }

    fun setSimilarSource(source: String) {
        _state.update { it.copy(similarSource = source) }
        loadSimilar()
    }

    fun setDescriptionFeedback(promptKey: String, action: String) {
        viewModelScope.launch {
            repo.setDescriptionFeedback(memeId, promptKey, action)
                .onSuccess { resp ->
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
        viewModelScope.launch {
            _state.update { it.copy(isSaving = true, error = null, saveSuccess = false) }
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
                        _state.update { it.copy(isSaving = false, saveSuccess = true) }
                    } catch (e: Exception) {
                        Log.e(TAG, "saveToGallery: body read/write failed id=${meme.id}", e)
                        _state.update { it.copy(isSaving = false, error = "Save failed: ${e.message}") }
                        return@onSuccess
                    }
                    // Best effort: the repository logs a failure; it never changes the save outcome.
                    runCatching { repo.recordSave(meme.id, searchId) }
                }
                .onFailure { e ->
                    Log.e(TAG, "saveToGallery: download failed id=${meme.id}", e)
                    _state.update { it.copy(isSaving = false, error = "Download failed: ${e.message}") }
                }
        }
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
        contributeGeneration++
        contributeJobs.cancel()
        contributeJobs = SupervisorJob(viewModelScope.coroutineContext[Job])
        _state.update { it.copy(contribute = ContributeState(active = visible)) }
        if (visible) loadContributionContext()
    }

    private fun loadContributionContext() {
        launchContribute { gen ->
            val outcome = contributions.context(memeId)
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
        launchContribute { gen ->
            val outcome = contributions.suggestNote(memeId, sheet.text)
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
        launchContribute { gen ->
            val outcome = contributions.suggestFlag(memeId, reason, comment, duplicateOf)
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