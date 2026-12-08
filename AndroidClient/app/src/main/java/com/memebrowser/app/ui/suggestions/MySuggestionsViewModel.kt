package com.memebrowser.app.ui.suggestions

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.auth.AuthRepository
import com.memebrowser.app.data.auth.AuthState
import com.memebrowser.app.data.contributions.ContributionsRepository
import com.memebrowser.app.data.contributions.Outcome
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import javax.inject.Inject

data class MySuggestionsUiState(
    /** A caller is signed in on the selected environment; otherwise nothing is loaded or kept. */
    val signedIn: Boolean = false,
    val rows: List<SuggestionRow> = emptyList(),
    val loading: Boolean = false,
    /** The first page could not be read: the screen offers "Try again". */
    val loadFailed: Boolean = false,
    val loadingMore: Boolean = false,
    /** A withdraw is in flight. */
    val busy: Boolean = false,
    val nextCursor: String? = null,
    val error: String? = null,
) {
    val hasMore: Boolean get() = nextCursor != null

    // Rows carry untrusted text; the cursor is opaque. Neither is printed.
    override fun toString(): String =
        "MySuggestionsUiState(signedIn=$signedIn, rows=${rows.size}, loading=$loading, failed=$loadFailed, more=$hasMore)"
}

/**
 * "My suggestions" of the SELECTED environment (D18): the first page, "Show more" by cursor (manual pages like
 * `SearchViewModel.loadMore`) and withdraw, which reloads the first page like the web.
 *
 * The list belongs to one caller: when the selected environment or the sign-in state changes (sign-out included), the
 * loaded rows are dropped AT ONCE and every request still in flight is cancelled and ignored (D1). Nothing here logs.
 */
@HiltViewModel
class MySuggestionsViewModel @Inject constructor(
    private val repo: ContributionsRepository,
    auth: AuthRepository,
    urlProvider: UrlProvider,
) : ViewModel() {

    private val _state = MutableStateFlow(MySuggestionsUiState())
    val state: StateFlow<MySuggestionsUiState> = _state.asStateFlow()

    /** Bumped on every caller change; a result of an older generation is dropped. */
    private var generation = 0

    /** Parent of every request of the current caller, cancelled when the caller changes. */
    private var callerJob: Job = SupervisorJob(viewModelScope.coroutineContext[Job])

    init {
        viewModelScope.launch {
            combine(urlProvider.environmentId, auth.state) { id, auth -> id to (auth as? AuthState.SignedIn) }
                .distinctUntilChanged()
                .collect { (id, signedIn) -> onCaller(signedIn != null && id != null) }
        }
    }

    private fun onCaller(signedIn: Boolean) {
        generation++
        callerJob.cancel()
        callerJob = SupervisorJob(viewModelScope.coroutineContext[Job])
        _state.value = MySuggestionsUiState(signedIn = signedIn)
        if (signedIn) loadFirstPage()
    }

    /** "Try again" after a failed first load. */
    fun retry() {
        val s = _state.value
        if (!s.signedIn || s.loading) return
        loadFirstPage()
    }

    /** Never while a withdraw or another load runs; the flag is set before the request starts, so a second tap is a no-op. */
    fun showMore() {
        var cursor: String? = null
        _state.update { s ->
            cursor = null // the update may run more than once: only its last run counts
            val c = s.nextCursor
            if (c == null || !s.signedIn || s.busy || s.loading || s.loadingMore) return@update s
            cursor = c
            s.copy(loadingMore = true, error = null)
        }
        val from = cursor ?: return
        launchForCaller { gen ->
            val outcome = repo.mine(null, from)
            if (gen != generation) return@launchForCaller
            when (outcome) {
                is Outcome.Ok -> _state.update {
                    it.copy(
                        rows = (it.rows + outcome.value.items.map(::suggestionRow)).distinctBy { row -> row.id },
                        nextCursor = outcome.value.nextCursor,
                        loadingMore = false,
                    )
                }
                else -> _state.update { it.copy(loadingMore = false, error = loadMessageFor(outcome)) }
            }
        }
    }

    /** Never while "Show more" or another withdraw runs; `busy` is set before the request starts. */
    fun withdraw(id: String) {
        var start = false
        _state.update { s ->
            start = false // the update may run more than once: only its last run counts
            if (!s.signedIn || s.busy || s.loadingMore) return@update s
            start = true
            s.copy(busy = true, error = null)
        }
        if (!start) return
        launchForCaller { gen ->
            val outcome = repo.withdraw(id)
            if (gen != generation) return@launchForCaller
            when (outcome) {
                is Outcome.Ok -> {
                    _state.update { it.copy(busy = false) }
                    loadFirstPage()
                }
                // The row may have changed meanwhile (not_pending, already_decided...): show the text and the fresh list.
                is Outcome.Refused -> {
                    _state.update { it.copy(busy = false, error = messageFor(outcome)) }
                    loadFirstPage(keepError = true)
                }
                else -> _state.update { it.copy(busy = false, error = messageFor(outcome)) }
            }
        }
    }

    fun dismissError() = _state.update { it.copy(error = null) }

    /** Replaces the list with the first page; the old rows stay on screen until it answers. */
    private fun loadFirstPage(keepError: Boolean = false) {
        launchForCaller { gen ->
            _state.update { it.copy(loading = true, loadFailed = false, error = if (keepError) it.error else null) }
            val outcome = repo.mine(null)
            if (gen != generation) return@launchForCaller
            when (outcome) {
                is Outcome.Ok -> _state.update {
                    it.copy(
                        rows = outcome.value.items.map(::suggestionRow).distinctBy { row -> row.id },
                        nextCursor = outcome.value.nextCursor,
                        loading = false,
                        loadingMore = false,
                    )
                }
                else -> _state.update {
                    it.copy(loading = false, loadFailed = it.rows.isEmpty(), error = loadMessageFor(outcome))
                }
            }
        }
    }

    private fun launchForCaller(block: suspend (generation: Int) -> Unit) {
        val gen = generation
        CoroutineScope(viewModelScope.coroutineContext + callerJob).launch { block(gen) }
    }
}
