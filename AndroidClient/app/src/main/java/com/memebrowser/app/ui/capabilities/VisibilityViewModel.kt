package com.memebrowser.app.ui.capabilities

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.capabilities.CapabilitiesRepository
import com.memebrowser.app.data.capabilities.CapabilitiesStatus
import com.memebrowser.app.data.capabilities.FeatureVisibility
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.stateIn
import javax.inject.Inject

/** Exposes what the selected backend lets the app show, and whether it could be read; NavGraph passes it down. */
@HiltViewModel
class VisibilityViewModel @Inject constructor(
    private val capabilities: CapabilitiesRepository,
    private val urlProvider: UrlProvider,
) : ViewModel() {
    val visibility: StateFlow<FeatureVisibility> = capabilities.visibility
        .stateIn(viewModelScope, SharingStarted.Eagerly, FeatureVisibility.ALL)

    val status: StateFlow<CapabilitiesStatus> = capabilities.status
        .stateIn(viewModelScope, SharingStarted.Eagerly, CapabilitiesStatus.Loading)

    /** The selected environment id, for [showUnreachable]. */
    val environmentId: StateFlow<String?> = urlProvider.environmentId

    /** "Try again" on the unreachable screen. */
    fun retry() {
        capabilities.refresh(urlProvider.current())
    }
}
