package com.memebrowser.app.ui.settings

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.memebrowser.app.data.auth.AuthRepository
import com.memebrowser.app.data.auth.AuthState
import com.memebrowser.app.data.settings.AppSettingsStore
import com.memebrowser.app.data.tracker.TrackerSettingsStore
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import javax.inject.Inject

data class SettingsUiState(
    val checkUpdatesOnStartup: Boolean = AppSettingsStore.DEFAULT_CHECK_UPDATES,
    val uploadBatchSize: Int = TrackerSettingsStore.DEFAULT_BATCH_SIZE,
    val resultsPerPage: Int = AppSettingsStore.DEFAULT_RESULTS_PER_PAGE,
    val gridMinSizeDp: Int = AppSettingsStore.DEFAULT_GRID_MIN_SIZE_DP,
    val account: AccountRow = AccountRow.Hidden,
)

/** The Account section of Settings for the selected backend. */
sealed interface AccountRow {
    /** Not a prod backend: no sign-in. */
    object Hidden : AccountRow

    /** Prod, signed out (anonymous browsing allowed, otherwise the gate covers Settings). */
    object SignIn : AccountRow

    data class SignedIn(val label: String) : AccountRow
}

internal fun accountRow(state: AuthState): AccountRow = when (state) {
    AuthState.NotRequired -> AccountRow.Hidden
    AuthState.SignedOut -> AccountRow.SignIn
    is AuthState.SignedIn -> AccountRow.SignedIn("Signed in as ${state.displayName} (${state.role})")
}

@HiltViewModel
class SettingsViewModel @Inject constructor(
    private val app: AppSettingsStore,
    private val tracker: TrackerSettingsStore,
    private val auth: AuthRepository,
) : ViewModel() {

    val state: StateFlow<SettingsUiState> = combine(
        app.checkUpdatesOnStartup,
        tracker.batchSize,
        app.resultsPerPage,
        app.gridMinSizeDp,
        auth.state,
    ) { check, batch, perPage, grid, authState ->
        SettingsUiState(check, batch, perPage, grid, accountRow(authState))
    }
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), SettingsUiState())

    fun setCheckUpdatesOnStartup(enabled: Boolean) {
        viewModelScope.launch { app.setCheckUpdatesOnStartup(enabled) }
    }

    fun setUploadBatchSize(size: Int) {
        viewModelScope.launch { tracker.setBatchSize(size) }
    }

    fun setResultsPerPage(size: Int) {
        viewModelScope.launch { app.setResultsPerPage(size) }
    }

    fun setGridMinSizeDp(size: Int) {
        viewModelScope.launch { app.setGridMinSizeDp(size) }
    }

    /** Never crashes: a storage or other unexpected failure is swallowed (the repository already forgot the session). */
    fun signOut() {
        viewModelScope.launch {
            try {
                auth.signOut()
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // Nothing to show: the account row follows the session state.
            }
        }
    }
}
