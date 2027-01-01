package com.memebrowser.app.ui.search

import androidx.lifecycle.SavedStateHandle
import app.cash.turbine.test
import com.memebrowser.app.data.model.BackendEnvironment
import com.memebrowser.app.data.repository.EnvironmentWithSelection
import com.memebrowser.app.data.repository.EnvironmentRepository
import com.memebrowser.app.data.repository.MemeRepository
import com.memebrowser.app.data.settings.AppSettingsStore
import com.memebrowser.app.util.MainDispatcherRule
import com.memebrowser.app.util.fakeSearchEmpty
import com.memebrowser.app.util.fakeSearchPage1
import com.memebrowser.app.util.fakeSearchPage2
import io.mockk.coEvery
import io.mockk.coVerify
import io.mockk.every
import io.mockk.mockk
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class SearchViewModelTest {

    @get:Rule
    val mainDispatcherRule = MainDispatcherRule()

    private lateinit var repo: MemeRepository
    private lateinit var envRepo: EnvironmentRepository
    private lateinit var settings: AppSettingsStore
    private val selectedEnvId = MutableStateFlow("env-1")
    private lateinit var viewModel: SearchViewModel

    private lateinit var environments: MutableStateFlow<List<EnvironmentWithSelection>>

    @Before
    fun setup() {
        repo = mockk(relaxed = true)
        envRepo = mockk(relaxed = true)
        every { envRepo.selectedEnvironmentId } returns selectedEnvId
        settings = mockk(relaxed = true)
        every { settings.resultsPerPage } returns flowOf(20)
        every { settings.gridMinSizeDp } returns flowOf(160)
        coEvery { repo.search(any(), any(), any(), any()) } returns Result.success(fakeSearchPage1)
        environments = MutableStateFlow(environmentList(selected = "dev"))
        every { envRepo.environmentsWithSelection } returns environments
        coEvery { repo.healthCheck(any()) } returns Result.success(Unit)
    }

    @Test
    fun `health status follows the selected environment`() = runTest {
        coEvery { repo.healthCheck("https://prod.example") } returns Result.failure(Exception("down"))
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)
        assertEquals(HealthStatus.Online, viewModel.state.value.healthStatus)

        environments.value = environmentList(selected = "prod")

        assertEquals(HealthStatus.Offline, viewModel.state.value.healthStatus)
    }

    private fun environmentList(selected: String) = listOf("dev" to "http://dev.example", "prod" to "https://prod.example")
        .map { (id, url) -> EnvironmentWithSelection(BackendEnvironment(id, id, url, false), id == selected) }

    @Test
    fun `initial load populates items from search`() = runTest {
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)
        viewModel.state.test {
            val state = awaitItem()
            assertEquals(2, state.items.size)
            assertFalse(state.isLoading)
            assertNull(state.error)
        }
    }

    @Test
    fun `health check on init sets Online status`() = runTest {
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)
        viewModel.state.test {
            assertEquals(HealthStatus.Online, awaitItem().healthStatus)
        }
    }

    @Test
    fun `health check failure sets Offline status`() = runTest {
        coEvery { repo.healthCheck(any()) } returns Result.failure(Exception("unreachable"))
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)
        viewModel.state.test {
            assertEquals(HealthStatus.Offline, awaitItem().healthStatus)
        }
    }

    @Test
    fun `search error propagates to state`() = runTest {
        coEvery { repo.search(any(), any(), any(), any()) } returns Result.failure(Exception("timeout"))
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)
        viewModel.state.test {
            val state = awaitItem()
            assertEquals("timeout", state.error)
            assertTrue(state.items.isEmpty())
        }
    }

    @Test
    fun `loadMore appends next page and clears cursor when done`() = runTest {
        coEvery { repo.search(null, null, null, any()) } returns Result.success(fakeSearchPage1)
        coEvery { repo.search(null, null, "cursor-abc", any()) } returns Result.success(fakeSearchPage2)
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)

        viewModel.loadMore()

        viewModel.state.test {
            val state = awaitItem()
            assertEquals(3, state.items.size)
            assertFalse(state.hasNext)
            assertNull(state.nextCursor)
        }
    }

    @Test
    fun `loadMore is no-op when hasNext is false`() = runTest {
        coEvery { repo.search(any(), any(), any(), any()) } returns Result.success(fakeSearchEmpty)
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)

        viewModel.loadMore()

        coVerify(exactly = 1) { repo.search(any(), any(), any(), any()) }
    }

    @Test
    fun `facet toggle adds facet and re-searches`() = runTest {
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)
        viewModel.onFacetToggle("tag", "dev")

        viewModel.state.test {
            val state = awaitItem()
            assertEquals(1, state.activeFacets.size)
            assertEquals("tag", state.activeFacets[0].category)
            assertEquals("dev", state.activeFacets[0].value)
        }
        coVerify(atLeast = 2) { repo.search(any(), any(), any(), any()) }
    }

    @Test
    fun `facet toggle removes already-active facet`() = runTest {
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)
        viewModel.onFacetToggle("tag", "dev")
        viewModel.onFacetToggle("tag", "dev")

        viewModel.state.test {
            assertTrue(awaitItem().activeFacets.isEmpty())
        }
    }

    @Test
    fun `query change is debounced — rapid changes trigger only one search`() = runTest(
        mainDispatcherRule.dispatcher
    ) {
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)
        // Drain the initial search triggered by init
        advanceTimeBy(500)

        viewModel.onQueryChange("a")
        viewModel.onQueryChange("ab")
        viewModel.onQueryChange("abc")
        advanceTimeBy(500) // past the 400 ms debounce

        // 1 initial + 1 debounced (not 1 per keystroke)
        coVerify(exactly = 2) { repo.search(any(), any(), any(), any()) }
    }

    @Test
    fun `dismissError clears error field`() = runTest {
        coEvery { repo.search(any(), any(), any(), any()) } returns Result.failure(Exception("err"))
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)
        viewModel.dismissError()

        viewModel.state.test {
            assertNull(awaitItem().error)
        }
    }

    // --- per-environment query tests ---

    @Test
    fun `switching environment triggers immediate search`() = runTest {
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)
        advanceTimeBy(500)

        selectedEnvId.value = "env-2"
        advanceTimeBy(100)

        coVerify(atLeast = 2) { repo.search(any(), any(), any(), any()) }
    }

    @Test
    fun `switching to new environment resets query to empty`() = runTest {
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)
        advanceTimeBy(500)

        viewModel.onQueryChange("cats")
        advanceTimeBy(500)

        selectedEnvId.value = "env-2"
        advanceTimeBy(100)

        viewModel.state.test {
            assertEquals("", awaitItem().query)
        }
    }

    @Test
    fun `switching back to previous environment restores saved query`() = runTest {
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)
        advanceTimeBy(500)

        // Type "cats" while on env-1
        viewModel.onQueryChange("cats")
        advanceTimeBy(500)

        // Switch to env-2, type "dogs"
        selectedEnvId.value = "env-2"
        advanceTimeBy(100)
        viewModel.onQueryChange("dogs")
        advanceTimeBy(500)

        // Switch back to env-1 — "cats" must be restored
        selectedEnvId.value = "env-1"
        advanceTimeBy(100)

        viewModel.state.test {
            assertEquals("cats", awaitItem().query)
        }
    }

    @Test
    fun `pending_tag in SavedStateHandle is applied as active facet on init`() = runTest {
        val handle = SavedStateHandle(mapOf("pending_tag" to "emotion:funny"))
        viewModel = SearchViewModel(handle, repo, envRepo, settings)

        viewModel.state.test {
            val state = awaitItem()
            assertTrue(state.activeFacets.any { it.category == "emotion" && it.value == "funny" })
        }
    }

    @Test
    fun `pending_tag is cleared from SavedStateHandle after being applied`() = runTest {
        val handle = SavedStateHandle(mapOf("pending_tag" to "emotion:funny"))
        viewModel = SearchViewModel(handle, repo, envRepo, settings)

        // Wait for init to process
        viewModel.state.test { awaitItem() }

        assertNull(handle.get<String>("pending_tag"))
    }

    // --- search id for the failed-search capture (epic meme-popularity, S6) ---

    @Test
    fun `the search id of the response is kept in the state`() = runTest {
        coEvery { repo.search(any(), any(), any(), any()) } returns Result.success(fakeSearchPage1.copy(searchId = "s1"))
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)

        viewModel.state.test { assertEquals("s1", awaitItem().searchId) }
    }

    @Test
    fun `loadMore replaces the id with the new page's id and keeps it when the page has none`() = runTest {
        coEvery { repo.search(null, null, null, any()) } returns Result.success(fakeSearchPage1.copy(searchId = "s1"))
        coEvery { repo.search(null, null, "cursor-abc", any()) } returns Result.success(fakeSearchPage2.copy(searchId = "s2"))
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)
        viewModel.loadMore()
        viewModel.state.test { assertEquals("s2", awaitItem().searchId) }

        coEvery { repo.search(null, null, "cursor-abc", any()) } returns Result.success(fakeSearchPage2)
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)
        viewModel.loadMore()
        viewModel.state.test { assertEquals("s1", awaitItem().searchId) }
    }

    @Test
    fun `a new search whose response has no id clears the id`() = runTest(mainDispatcherRule.dispatcher) {
        coEvery { repo.search(null, null, null, any()) } returns Result.success(fakeSearchPage1.copy(searchId = "s1"))
        coEvery { repo.search("cats", null, null, any()) } returns Result.success(fakeSearchPage1)
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)
        advanceTimeBy(500)
        assertEquals("s1", viewModel.state.value.searchId)

        viewModel.onQueryChange("cats")
        advanceTimeBy(500)

        assertNull(viewModel.state.value.searchId)
    }

    @Test
    fun `switching environment drops the id of the previous environment`() = runTest(mainDispatcherRule.dispatcher) {
        coEvery { repo.search(any(), any(), any(), any()) } returnsMany listOf(
            Result.success(fakeSearchPage1.copy(searchId = "s1")), Result.success(fakeSearchPage1))
        viewModel = SearchViewModel(SavedStateHandle(), repo, envRepo, settings)
        advanceTimeBy(500)
        assertEquals("s1", viewModel.state.value.searchId)

        selectedEnvId.value = "env-2"
        advanceTimeBy(500)

        assertNull(viewModel.state.value.searchId)
    }
}