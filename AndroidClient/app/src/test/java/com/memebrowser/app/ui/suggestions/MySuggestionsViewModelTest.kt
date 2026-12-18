package com.memebrowser.app.ui.suggestions

import android.util.Log
import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.auth.AuthRepository
import com.memebrowser.app.data.auth.AuthState
import com.memebrowser.app.data.contributions.ContributionKind
import com.memebrowser.app.data.contributions.ContributionPageView
import com.memebrowser.app.data.contributions.ContributionView
import com.memebrowser.app.data.contributions.ContributionsRepository
import com.memebrowser.app.data.contributions.Outcome
import com.memebrowser.app.util.MainDispatcherRule
import io.mockk.coEvery
import io.mockk.coVerify
import io.mockk.every
import io.mockk.mockk
import io.mockk.mockkStatic
import io.mockk.unmockkStatic
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.test.runTest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class MySuggestionsViewModelTest {

    @get:Rule
    val mainDispatcherRule = MainDispatcherRule()

    private val repo = mockk<ContributionsRepository>()
    private val auth = mockk<AuthRepository>()
    private val authState = MutableStateFlow<AuthState>(AuthState.SignedIn("Ann", "contributor"))
    private val urls = UrlProvider()
    private val logged = mutableListOf<String>()

    private val secretText = "SECRET-NOTE-TEXT-51c2"
    private val secretComment = "SECRET-REVIEW-COMMENT-0a9e"

    private fun note(id: String, text: String = "note $id", status: String = "pending") =
        ContributionView(id, ContributionKind.NOTE, "11111111-2222-3333-4444-555555555555", status, "t", "t", mapOf("text" to text), null)

    @Before
    fun setUp() {
        every { auth.state } returns authState
        urls.setEnvironmentId("env-prod")
        urls.setBaseUrl("https://memes.example/")
        mockkStatic(Log::class)
        every { Log.d(any(), any()) } answers { logged += secondArg<String>(); 0 }
        every { Log.i(any(), any()) } answers { logged += secondArg<String>(); 0 }
        every { Log.w(any(), any<String>()) } answers { logged += secondArg<String>(); 0 }
        every { Log.e(any(), any()) } answers { logged += secondArg<String>(); 0 }
        every { Log.e(any(), any(), any()) } answers { logged += secondArg<String>(); 0 }
        every { Log.w(any(), any<String>(), any()) } answers { logged += secondArg<String>(); 0 }
    }

    @After
    fun tearDown() {
        unmockkStatic(Log::class)
    }

    private fun viewModel() = MySuggestionsViewModel(repo, auth, urls)

    @Test
    fun `signed out loads nothing`() = runTest {
        authState.value = AuthState.SignedOut
        val vm = viewModel()
        assertTrue(vm.state.value.rows.isEmpty())
        assertFalse(vm.state.value.loading)
        coVerify(exactly = 0) { repo.mine(any(), any(), any()) }
    }

    @Test
    fun `signed in loads the first page`() = runTest {
        coEvery { repo.mine(null, null, any()) } returns Outcome.Ok(ContributionPageView(listOf(note("a"), note("b")), null))
        val vm = viewModel()
        assertEquals(listOf("a", "b"), vm.state.value.rows.map { it.id })
        assertFalse(vm.state.value.loading)
        assertFalse(vm.state.value.hasMore)
        assertNull(vm.state.value.error)
    }

    @Test
    fun `sign out drops the loaded list at once`() = runTest {
        coEvery { repo.mine(null, null, any()) } returns Outcome.Ok(ContributionPageView(listOf(note("a")), "cur-1"))
        val vm = viewModel()
        assertEquals(1, vm.state.value.rows.size)

        authState.value = AuthState.SignedOut

        assertTrue(vm.state.value.rows.isEmpty())
        assertFalse(vm.state.value.hasMore)
        assertFalse(vm.state.value.signedIn)
    }

    @Test
    fun `a page that answers after sign out is dropped`() = runTest {
        val answer = CompletableDeferred<Outcome<ContributionPageView>>()
        coEvery { repo.mine(null, null, any()) } coAnswers { answer.await() }
        val vm = viewModel()
        assertTrue(vm.state.value.loading)

        authState.value = AuthState.SignedOut
        answer.complete(Outcome.Ok(ContributionPageView(listOf(note("a")), null)))

        assertTrue(vm.state.value.rows.isEmpty())
        assertFalse(vm.state.value.loading)
    }

    @Test
    fun `an environment switch drops the list and loads again`() = runTest {
        coEvery { repo.mine(null, null, any()) } returns Outcome.Ok(ContributionPageView(listOf(note("a")), null))
        val vm = viewModel()
        coEvery { repo.mine(null, null, any()) } returns Outcome.Ok(ContributionPageView(listOf(note("z")), null))

        urls.setEnvironmentId("env-other")

        assertEquals(listOf("z"), vm.state.value.rows.map { it.id })
        coVerify(exactly = 2) { repo.mine(null, null, any()) }
    }

    @Test
    fun `show more appends the next page`() = runTest {
        coEvery { repo.mine(null, null, any()) } returns Outcome.Ok(ContributionPageView(listOf(note("a")), "cur-1"))
        coEvery { repo.mine(null, "cur-1", any()) } returns Outcome.Ok(ContributionPageView(listOf(note("b")), null))
        val vm = viewModel()
        assertTrue(vm.state.value.hasMore)

        vm.showMore()

        assertEquals(listOf("a", "b"), vm.state.value.rows.map { it.id })
        assertFalse(vm.state.value.hasMore)
        assertFalse(vm.state.value.loadingMore)
    }

    @Test
    fun `show more failing keeps the rows and says so`() = runTest {
        coEvery { repo.mine(null, null, any()) } returns Outcome.Ok(ContributionPageView(listOf(note("a")), "cur-1"))
        coEvery { repo.mine(null, "cur-1", any()) } returns Outcome.NetworkError
        val vm = viewModel()

        vm.showMore()

        assertEquals(listOf("a"), vm.state.value.rows.map { it.id })
        assertTrue(vm.state.value.hasMore)
        assertEquals("Something went wrong.", vm.state.value.error)
    }

    @Test
    fun `a failed first load offers a retry`() = runTest {
        coEvery { repo.mine(null, null, any()) } returns Outcome.NetworkError
        val vm = viewModel()
        assertTrue(vm.state.value.loadFailed)
        assertEquals("Something went wrong.", vm.state.value.error)

        coEvery { repo.mine(null, null, any()) } returns Outcome.Ok(ContributionPageView(listOf(note("a")), null))
        vm.retry()

        assertFalse(vm.state.value.loadFailed)
        assertNull(vm.state.value.error)
        assertEquals(1, vm.state.value.rows.size)
    }

    @Test
    fun `withdraw reloads the first page`() = runTest {
        coEvery { repo.mine(null, null, any()) } returns Outcome.Ok(ContributionPageView(listOf(note("a")), null))
        val vm = viewModel()
        coEvery { repo.withdraw("a") } returns Outcome.Ok(note("a", status = "withdrawn"))
        coEvery { repo.mine(null, null, any()) } returns Outcome.Ok(ContributionPageView(listOf(note("a", status = "withdrawn")), null))

        vm.withdraw("a")

        coVerify(exactly = 1) { repo.withdraw("a") }
        coVerify(exactly = 2) { repo.mine(null, null, any()) }
        assertEquals("Withdrawn", vm.state.value.rows.single().stateLabel)
        assertFalse(vm.state.value.rows.single().canWithdraw)
        assertFalse(vm.state.value.busy)
    }

    @Test
    fun `withdraw refused shows the code text and reloads`() = runTest {
        coEvery { repo.mine(null, null, any()) } returns Outcome.Ok(ContributionPageView(listOf(note("a")), null))
        val vm = viewModel()
        coEvery { repo.withdraw("a") } returns Outcome.Refused("not_pending")

        vm.withdraw("a")

        assertEquals("It was already settled.", vm.state.value.error)
        coVerify(exactly = 2) { repo.mine(null, null, any()) }
    }

    @Test
    fun `withdraw network error says try again and keeps the list`() = runTest {
        coEvery { repo.mine(null, null, any()) } returns Outcome.Ok(ContributionPageView(listOf(note("a")), null))
        val vm = viewModel()
        coEvery { repo.withdraw("a") } returns Outcome.NetworkError

        vm.withdraw("a")

        assertEquals("Couldn't send. Try again.", vm.state.value.error)
        assertEquals(1, vm.state.value.rows.size)
        assertFalse(vm.state.value.busy)
    }

    @Test
    fun `withdraw not allowed shows the fixed text`() = runTest {
        coEvery { repo.mine(null, null, any()) } returns Outcome.Ok(ContributionPageView(listOf(note("a")), null))
        val vm = viewModel()
        coEvery { repo.withdraw("a") } returns Outcome.NotAllowed

        vm.withdraw("a")

        assertEquals("Suggestions are not available for your account.", vm.state.value.error)
    }

    @Test
    fun `nothing of the text or the comment is logged`() = runTest {
        val row = note("a", text = secretText).copy(
            decision = com.memebrowser.app.data.contributions.Decision(
                com.memebrowser.app.data.contributions.DecisionResult.REJECTED, secretComment, "t",
            ),
        )
        coEvery { repo.mine(null, null, any()) } returns Outcome.Ok(ContributionPageView(listOf(row), "cur-1"))
        coEvery { repo.mine(null, "cur-1", any()) } returns Outcome.NetworkError
        coEvery { repo.withdraw(any()) } returns Outcome.Refused("not_pending")
        val vm = viewModel()
        vm.showMore()
        vm.withdraw("a")
        authState.value = AuthState.SignedOut

        assertTrue(logged.none { it.contains(secretText) || it.contains(secretComment) || it.contains("cur-1") })
    }

    // --- final review fixes: showMore and withdraw never overlap ---

    @Test
    fun `show more during a withdraw does nothing`() = runTest {
        coEvery { repo.mine(null, null, any()) } returns Outcome.Ok(ContributionPageView(listOf(note("a")), "cur-1"))
        val answer = CompletableDeferred<Outcome<ContributionView>>()
        coEvery { repo.withdraw("a") } coAnswers { answer.await() }
        val vm = viewModel()
        vm.withdraw("a")
        assertTrue(vm.state.value.busy)
        vm.showMore()
        coVerify(exactly = 0) { repo.mine(any(), "cur-1", any()) }
        assertFalse(vm.state.value.loadingMore)
        answer.complete(Outcome.NetworkError)
    }

    @Test
    fun `withdraw during show more does nothing`() = runTest {
        coEvery { repo.mine(null, null, any()) } returns Outcome.Ok(ContributionPageView(listOf(note("a")), "cur-1"))
        val more = CompletableDeferred<Outcome<ContributionPageView>>()
        coEvery { repo.mine(null, "cur-1", any()) } coAnswers { more.await() }
        coEvery { repo.withdraw(any()) } returns Outcome.Ok(note("a", status = "withdrawn"))
        val vm = viewModel()
        vm.showMore()
        assertTrue(vm.state.value.loadingMore)
        vm.withdraw("a")
        coVerify(exactly = 0) { repo.withdraw(any()) }
        assertFalse(vm.state.value.busy)
        more.complete(Outcome.NetworkError)
    }

    @Test
    fun `the busy and loading-more flags are set before the request starts`() = runTest {
        coEvery { repo.mine(null, null, any()) } returns Outcome.Ok(ContributionPageView(listOf(note("a")), "cur-1"))
        val vm = viewModel()
        var seenLoadingMore = false
        coEvery { repo.mine(null, "cur-1", any()) } coAnswers {
            seenLoadingMore = vm.state.value.loadingMore
            Outcome.Ok(ContributionPageView(emptyList(), null))
        }
        vm.showMore()
        assertTrue(seenLoadingMore)
        var seenBusy = false
        coEvery { repo.withdraw("a") } coAnswers { seenBusy = vm.state.value.busy; Outcome.NetworkError }
        vm.withdraw("a")
        assertTrue(seenBusy)
    }
}
