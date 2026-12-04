package com.memebrowser.app.ui.settings

import com.memebrowser.app.data.auth.AuthRepository
import com.memebrowser.app.data.auth.AuthState
import com.memebrowser.app.data.settings.AppSettingsStore
import com.memebrowser.app.data.tracker.TrackerSettingsStore
import com.memebrowser.app.util.MainDispatcherRule
import io.mockk.coEvery
import io.mockk.coVerify
import io.mockk.every
import io.mockk.mockk
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class SettingsViewModelTest {

    @get:Rule
    val mainDispatcherRule = MainDispatcherRule()

    private val authState = MutableStateFlow<AuthState>(AuthState.NotRequired)
    private val app = mockk<AppSettingsStore>(relaxed = true).also {
        every { it.checkUpdatesOnStartup } returns flowOf(true)
        every { it.resultsPerPage } returns flowOf(AppSettingsStore.DEFAULT_RESULTS_PER_PAGE)
        every { it.gridMinSizeDp } returns flowOf(AppSettingsStore.DEFAULT_GRID_MIN_SIZE_DP)
    }
    private val tracker = mockk<TrackerSettingsStore>(relaxed = true).also {
        every { it.batchSize } returns flowOf(TrackerSettingsStore.DEFAULT_BATCH_SIZE)
    }
    private val auth = mockk<AuthRepository>(relaxed = true).also { every { it.state } returns authState }

    @Test
    fun accountRowShowsNameRoleAndSignOut() = runTest {
        val vm = SettingsViewModel(app, tracker, auth)
        backgroundScope.launch { vm.state.collect {} }

        assertEquals(AccountRow.Hidden, vm.state.value.account)

        authState.value = AuthState.SignedOut
        assertEquals(AccountRow.SignIn, vm.state.first { it.account == AccountRow.SignIn }.account)

        authState.value = AuthState.SignedIn("Ann Lee", "contributor")
        val row = vm.state.first { it.account is AccountRow.SignedIn }.account as AccountRow.SignedIn
        assertEquals("Signed in as Ann Lee (contributor)", row.label)

        vm.signOut()
        coVerify(exactly = 1) { auth.signOut() }
    }

    @Test
    fun signOutFailureDoesNotCrash() = runTest {
        coEvery { auth.signOut() } throws java.io.IOException("disk full")
        val vm = SettingsViewModel(app, tracker, auth)

        vm.signOut()

        coVerify(exactly = 1) { auth.signOut() }
    }
}
