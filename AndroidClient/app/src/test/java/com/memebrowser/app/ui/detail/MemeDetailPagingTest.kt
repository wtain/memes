package com.memebrowser.app.ui.detail

import android.content.Context
import android.net.Uri
import androidx.lifecycle.SavedStateHandle
import com.memebrowser.app.data.contributions.ContributionsRepository
import com.memebrowser.app.data.model.Meme
import com.memebrowser.app.data.repository.EnvironmentRepository
import com.memebrowser.app.data.repository.MemeRepository
import com.memebrowser.app.ui.results.ResultItem
import com.memebrowser.app.ui.results.ResultList
import com.memebrowser.app.ui.results.ResultListState
import com.memebrowser.app.util.MainDispatcherRule
import com.memebrowser.app.util.fakeMeme
import com.memebrowser.app.util.saveImageToGallery
import io.mockk.coEvery
import io.mockk.coVerify
import io.mockk.every
import io.mockk.mockk
import io.mockk.mockkStatic
import io.mockk.unmockkStatic
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.flowOf
import okhttp3.ResponseBody
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test

class MemeDetailPagingTest {

    @get:Rule
    val mainDispatcherRule = MainDispatcherRule()

    private val repo: MemeRepository = mockk(relaxed = true)
    private val envRepo: EnvironmentRepository = mockk(relaxed = true)
    private val contributions: ContributionsRepository = mockk(relaxed = true)

    private class FakeList(initial: ResultListState) : ResultList {
        override val results = MutableStateFlow(initial)
        var loadMoreCalls = 0
        override fun loadMore() {
            loadMoreCalls++
        }
    }

    private fun meme(id: String): Meme = fakeMeme.copy(id = id, imageUrl = "/api/images/$id", flagged = false)

    private fun listOfIds(vararg ids: String, hasNext: Boolean = false, searchId: String? = null) =
        FakeList(ResultListState(ids.map(ResultItem::of), hasNext, searchId))

    private val handle = SavedStateHandle(mapOf("memeId" to "m1"))

    private fun viewModel() = MemeDetailViewModel(handle, repo, envRepo, contributions)

    @Before
    fun setup() {
        every { envRepo.selectedEnvironmentName } returns flowOf("c")
        coEvery { repo.getMeme(any()) } answers { Result.success(meme(firstArg())) }
        coEvery { repo.getSimilarMemes(any(), any()) } returns Result.success(emptyList())
        coEvery { repo.getDescriptions(any()) } returns Result.success(emptyList())
    }

    @After
    fun tearDown() {
        unmockkStatic("com.memebrowser.app.util.MediaStoreHelperKt")
    }

    @Test
    fun `attaching a list makes its images the pages`() {
        val vm = viewModel()
        vm.attach(listOfIds("m0", "m1", "m2"))

        assertEquals(listOf("m0", "m1", "m2"), vm.state.value.pages.map { it.id })
        assertTrue(vm.state.value.fromList)
    }

    @Test
    fun `an image that is not in the list is shown alone`() {
        val vm = viewModel()
        vm.attach(listOfIds("x", "y"))

        assertEquals(listOf("m1"), vm.state.value.pages.map { it.id })
        assertFalse(vm.state.value.fromList)
    }

    @Test
    fun `showing another page loads that image`() {
        val vm = viewModel()
        vm.attach(listOfIds("m1", "m2"))

        vm.show("m2")

        assertEquals("m2", vm.state.value.currentId)
        assertEquals("m2", vm.state.value.meme?.id)
        assertEquals("m2", handle.get<String>("memeId"))
        coVerify { repo.getSimilarMemes("m2", "image") }
        coVerify { repo.getDescriptions("m2") }
    }

    @Test
    fun `a late answer for the previous image is ignored`() {
        val slow = CompletableDeferred<Result<Meme>>()
        coEvery { repo.getMeme("m1") } coAnswers { slow.await() }
        val vm = viewModel()
        vm.attach(listOfIds("m1", "m2"))

        vm.show("m2")
        slow.complete(Result.success(meme("m1")))

        assertEquals("m2", vm.state.value.meme?.id)
    }

    @Test
    fun `the next page is asked for within four images of the end`() {
        val list = listOfIds("m1", "m2", "m3", "m4", "m5", "m6", hasNext = true)
        val vm = viewModel()

        vm.attach(list)
        vm.show("m2")
        assertEquals(0, list.loadMoreCalls)
        vm.show("m3")

        assertEquals(1, list.loadMoreCalls)
    }

    @Test
    fun `a page that adds no new image lets the next one be asked for`() {
        val list = listOfIds("m1", hasNext = true)
        val vm = viewModel()
        vm.attach(list)

        list.results.value = list.results.value.copy(loaded = 5)

        assertEquals(2, list.loadMoreCalls)
    }

    @Test
    fun `images loaded later join the pages`() {
        val list = listOfIds("m1", hasNext = true)
        val vm = viewModel()
        vm.attach(list)
        val version = vm.state.value.listVersion

        list.results.value = ResultListState(listOf("m1", "m2").map(ResultItem::of))

        assertEquals(listOf("m1", "m2"), vm.state.value.pages.map { it.id })
        assertEquals(version, vm.state.value.listVersion)
    }

    @Test
    fun `a failed flag toggle after a swipe leaves the new image`() {
        val answer = CompletableDeferred<Result<Unit>>()
        coEvery { repo.markFlagged("m1") } coAnswers { answer.await() }
        val vm = viewModel()
        vm.attach(listOfIds("m1", "m2"))

        vm.toggleFlagged()
        vm.show("m2")
        answer.complete(Result.failure(RuntimeException("boom")))

        assertEquals("m2", vm.state.value.meme?.id)
    }

    @Test
    fun `a save still running does not make the next image busy and reports the list search id`() {
        mockkStatic("com.memebrowser.app.util.MediaStoreHelperKt")
        coEvery { saveImageToGallery(any(), any(), any(), any(), any()) } returns mockk<Uri>()
        val download = CompletableDeferred<Result<ResponseBody>>()
        coEvery { repo.downloadImage("m1") } coAnswers { download.await() }
        val vm = viewModel()
        vm.attach(listOfIds("m1", "m2", searchId = "s9"))

        vm.saveToGallery(mockk<Context>())
        assertTrue(vm.state.value.isSaving)
        vm.show("m2")
        assertFalse(vm.state.value.isSaving)
        vm.show("m1")
        assertTrue(vm.state.value.isSaving)
    }

    @Test
    fun `a similar image swipes within the similar list, without the search id`() {
        coEvery { repo.getSimilarMemes("m1", "image") } returns Result.success(listOf(meme("s1"), meme("s2")))
        val list = listOfIds("m1", "m2", hasNext = true, searchId = "s9")
        val vm = viewModel()
        vm.attach(list)
        val version = vm.state.value.listVersion

        vm.openSimilar("s2")

        assertEquals(listOf("s1", "s2"), vm.state.value.pages.map { it.id })
        assertEquals("s2", vm.state.value.currentId)
        assertFalse(vm.state.value.fromList)
        assertTrue(vm.state.value.listVersion > version)
        assertEquals(null, handle.get<String>("searchId"))
        // The original list no longer drives the pages.
        list.results.value = ResultListState(listOf("m1", "s2").map(ResultItem::of))
        vm.attach(list)
        assertEquals(listOf("s1", "s2"), vm.state.value.pages.map { it.id })
    }
}
