package com.memebrowser.app.ui.search

import androidx.lifecycle.SavedStateHandle
import android.util.Log
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.memebrowser.app.data.model.Facet
import com.memebrowser.app.data.model.Meme
import com.memebrowser.app.data.repository.EnvironmentRepository
import com.memebrowser.app.data.repository.MemeRepository
import com.memebrowser.app.data.settings.AppSettingsStore
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.mapNotNull
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import javax.inject.Inject

enum class HealthStatus { Unknown, Online, Offline }

data class ActiveFacet(val category: String, val value: String) {
    override fun toString() = "$category:$value"
}

data class SearchUiState(
    val query: String = "",
    val items: List<Meme> = emptyList(),
    val facets: List<Facet> = emptyList(),
    val activeFacets: List<ActiveFacet> = emptyList(),
    val isLoading: Boolean = false,
    val isLoadingMore: Boolean = false,
    val error: String? = null,
    val nextCursor: String? = null,
    val hasNext: Boolean = false,
    /** Id of the latest search_history row the server returned for this list; sent with a save (S6). */
    val searchId: String? = null,
    val healthStatus: HealthStatus = HealthStatus.Unknown,
    val gridMinSizeDp: Int = AppSettingsStore.DEFAULT_GRID_MIN_SIZE_DP
)

@HiltViewModel
class SearchViewModel @Inject constructor(
    private val savedStateHandle: SavedStateHandle,
    private val repo: MemeRepository,
    private val envRepo: EnvironmentRepository,
    private val settings: AppSettingsStore
) : ViewModel() {

    private val selectedBaseUrl = envRepo.environmentsWithSelection.mapNotNull { envs ->
        (envs.firstOrNull { it.isSelected } ?: envs.firstOrNull())?.environment?.baseUrl
    }

    private val _state = MutableStateFlow(SearchUiState())
    val state: StateFlow<SearchUiState> = _state.asStateFlow()

    private var searchJob: Job? = null
    private val queryPerEnv = mutableMapOf<String, String>()
    private var currentEnvId: String? = null
    private var healthJob: Job? = null

    init {
        // The drawer's status belongs to the selected server: check again on a switch or an address edit.
        viewModelScope.launch {
            selectedBaseUrl.distinctUntilChanged().collect { checkHealth() }
        }
        viewModelScope.launch {
            settings.gridMinSizeDp.collect { dp -> _state.update { it.copy(gridMinSizeDp = dp) } }
        }
        // Consume a pending tag filter written by the detail screen before navigating back.
        viewModelScope.launch {
            savedStateHandle.getStateFlow<String?>("pending_tag", null).collect { raw ->
                if (raw != null) {
                    val parts = raw.split(":", limit = 2)
                    if (parts.size == 2) addFacetFilter(parts[0], parts[1])
                    savedStateHandle["pending_tag"] = null
                }
            }
        }
        viewModelScope.launch {
            envRepo.selectedEnvironmentId.collect { envId ->
                val isSwitch = currentEnvId != null && currentEnvId != envId
                Log.i(TAG, "Selected environment changed (switch=$isSwitch); searching again")
                currentEnvId = envId
                val restoredQuery = queryPerEnv[envId] ?: ""
                if (isSwitch) {
                    _state.update { it.copy(query = restoredQuery, activeFacets = emptyList(), facets = emptyList()) }
                } else {
                    _state.update { it.copy(query = restoredQuery) }
                }
                triggerSearch()
            }
        }
    }

    private fun addFacetFilter(category: String, value: String) {
        val facet = ActiveFacet(category, value)
        if (!_state.value.activeFacets.contains(facet)) {
            _state.update { it.copy(activeFacets = _state.value.activeFacets + facet) }
            triggerSearch()
        }
    }

    fun onQueryChange(query: String) {
        currentEnvId?.let { queryPerEnv[it] = query }
        _state.update { it.copy(query = query) }
        searchJob?.cancel()
        searchJob = viewModelScope.launch {
            delay(400)
            triggerSearch()
        }
    }

    fun onFacetToggle(category: String, value: String) {
        val facet = ActiveFacet(category, value)
        val current = _state.value.activeFacets
        val updated = if (current.contains(facet)) current - facet else current + facet
        _state.update { it.copy(activeFacets = updated) }
        triggerSearch()
    }

    fun removeFacet(facet: ActiveFacet) {
        _state.update { it.copy(activeFacets = it.activeFacets - facet) }
        triggerSearch()
    }

    fun loadMore() {
        val s = _state.value
        if (!s.hasNext || s.isLoadingMore || s.nextCursor == null) return
        viewModelScope.launch {
            _state.update { it.copy(isLoadingMore = true, error = null) }
            repo.search(
                query = s.query.takeIf { it.isNotBlank() },
                facets = s.activeFacets.joinToString(",").takeIf { it.isNotEmpty() },
                cursor = s.nextCursor,
                limit = settings.resultsPerPage.first()
            ).onSuccess { response ->
                _state.update { it.copy(
                    items = (it.items + (response.items ?: emptyList())).distinctBy { m -> m.id },
                    nextCursor = response.nextCursor,
                    hasNext = response.hasNext ?: false,
                    searchId = response.searchId ?: it.searchId,
                    isLoadingMore = false
                )}
            }.onFailure { e ->
                _state.update { it.copy(error = e.message, isLoadingMore = false) }
            }
        }
    }

    fun checkHealth() {
        healthJob?.cancel()
        healthJob = viewModelScope.launch {
            _state.update { it.copy(healthStatus = HealthStatus.Unknown) }
            val result = repo.healthCheck(selectedBaseUrl.first())
            ensureActive() // a cancelled check must not report the previous server's result
            result
                .onSuccess { _state.update { it.copy(healthStatus = HealthStatus.Online) } }
                .onFailure { _state.update { it.copy(healthStatus = HealthStatus.Offline) } }
        }
    }

    fun dismissError() = _state.update { it.copy(error = null) }

    private fun triggerSearch() {
        searchJob?.cancel()
        val s = _state.value
        searchJob = viewModelScope.launch {
            _state.update { it.copy(isLoading = true, error = null, items = emptyList(), nextCursor = null, hasNext = false, searchId = null) }
            repo.search(
                query = s.query.takeIf { it.isNotBlank() },
                facets = s.activeFacets.joinToString(",").takeIf { it.isNotEmpty() },
                cursor = null,
                limit = settings.resultsPerPage.first()
            ).onSuccess { response ->
                Log.i(TAG, "Search returned ${response.items?.size ?: 0} items")
                _state.update { it.copy(
                    items = response.items ?: emptyList(),
                    facets = response.facets ?: emptyList(),
                    nextCursor = response.nextCursor,
                    hasNext = response.hasNext ?: false,
                    searchId = response.searchId,
                    isLoading = false
                )}
            }.onFailure { e ->
                // A search replaced by a newer one is cancelled; it must not clear the newer one's loading state.
                if (e is CancellationException) throw e
                Log.w(TAG, "Search failed", e)
                _state.update { it.copy(error = e.message, isLoading = false) }
            }
        }
    }

    private companion object {
        const val TAG = "SearchViewModel"
    }
}