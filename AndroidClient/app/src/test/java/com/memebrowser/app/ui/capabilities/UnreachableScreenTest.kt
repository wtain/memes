package com.memebrowser.app.ui.capabilities

import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.capabilities.CapabilitiesRepository
import com.memebrowser.app.data.capabilities.CapabilitiesStatus
import com.memebrowser.app.data.capabilities.FeatureVisibility
import com.memebrowser.app.util.MainDispatcherRule
import io.mockk.every
import io.mockk.mockk
import io.mockk.verify
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

/** A7b D3 (Review Focus 1): the unreachable screen replaces the app only for a custom environment that failed to load. */
@OptIn(ExperimentalCoroutinesApi::class)
class UnreachableScreenTest {

    @get:Rule
    val mainDispatcherRule = MainDispatcherRule()

    @Test
    fun failedCustomEnvironmentShowsTheUnreachableScreen() {
        assertTrue(showUnreachable(CapabilitiesStatus.Failed, "custom-uuid", "search"))
        assertTrue(showUnreachable(CapabilitiesStatus.Failed, "custom-uuid", null))
        assertTrue(showUnreachable(CapabilitiesStatus.Failed, "custom-uuid", "detail/{memeId}?source={source}&searchId={searchId}"))
    }

    @Test
    fun builtInDevEnvironmentNeverShowsIt() {
        for (id in listOf("builtin-general", "builtin-it", "builtin-metal", null)) {
            assertFalse(showUnreachable(CapabilitiesStatus.Failed, id, "search"))
        }
    }

    @Test
    fun releaseBuildShowsItForEveryServerIncludingTheOldDevOnes() {
        for (id in listOf("prod-general", "prod-it", "prod-metal", "builtin-general", "builtin-it", "builtin-metal")) {
            assertTrue(showUnreachable(CapabilitiesStatus.Failed, id, "search", debug = false))
        }
        assertFalse(showUnreachable(CapabilitiesStatus.Failed, null, "search", debug = false))
    }

    @Test
    fun loadingAndReadyNeverShowIt() {
        assertFalse(showUnreachable(CapabilitiesStatus.Loading, "custom-uuid", "search"))
        assertFalse(showUnreachable(CapabilitiesStatus.Ready, "custom-uuid", "search"))
    }

    @Test
    fun theServerListSettingsAndAboutStayReachable() {
        for (route in listOf("environments", "settings", "about")) {
            assertFalse(showUnreachable(CapabilitiesStatus.Failed, "custom-uuid", route))
        }
    }

    @Test
    fun viewModelFollowsStatusAndEnvironmentAndRetryRefreshesTheSelectedUrl() = runTest {
        val status = MutableStateFlow<CapabilitiesStatus>(CapabilitiesStatus.Loading)
        val repo = mockk<CapabilitiesRepository>(relaxed = true).also {
            every { it.visibility } returns flowOf(FeatureVisibility.ALL)
            every { it.status } returns status
        }
        val urls = UrlProvider().also {
            it.setEnvironmentId("custom-uuid")
            it.setBaseUrl("https://prod.example/")
        }
        val vm = VisibilityViewModel(repo, urls)
        backgroundScope.launch { vm.status.collect {} }

        status.value = CapabilitiesStatus.Failed
        vm.status.first { it == CapabilitiesStatus.Failed }
        assertTrue(showUnreachable(vm.status.value, vm.environmentId.value, "search"))

        vm.retry()
        verify(exactly = 1) { repo.refresh("https://prod.example/") }

        urls.setEnvironmentId("builtin-general")
        assertFalse(showUnreachable(vm.status.value, vm.environmentId.value, "search"))
    }
}
