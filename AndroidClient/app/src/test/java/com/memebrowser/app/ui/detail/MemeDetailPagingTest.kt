package com.memebrowser.app.ui.detail

import android.content.Context
import android.net.Uri
import androidx.lifecycle.SavedStateHandle
import com.memebrowser.app.data.contributions.ContributionContextView
import com.memebrowser.app.data.contributions.ContributionsRepository
import com.memebrowser.app.data.contributions.Outcome
import com.memebrowser.app.data.model.DescriptionFeedbackResponse
import com.memebrowser.app.data.model.ImageDescription
import com.memebrowser.app.data.model.Meme
import com.memebrowser.app.data.repository.EnvironmentRepository
import com.memebrowser.app.data.repository.MemeRepository
import com.memebrowser.app.ui.results.ResultItem
import com.memebrowser.app.ui.results.ResultList
import com.memebrowser.app.ui.results.ResultListState
import com.memebrowser.app.ui.suggestions.SuggestionTexts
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
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.ResponseBody
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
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

        list.results.value = list.results.value.copy(cursor = "next")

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
        download.complete(Result.success(imageBody()))
        coVerify(timeout = 5_000) { repo.recordSave("m1", "s9") }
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

    private fun imageBody(): ResponseBody = "x".toResponseBody("image/jpeg".toMediaType())

    private fun stubGallery() {
        mockkStatic("com.memebrowser.app.util.MediaStoreHelperKt")
        coEvery { saveImageToGallery(any(), any(), any(), any(), any()) } returns mockk<Uri>()
        coEvery { repo.downloadImage(any()) } answers { Result.success(imageBody()) }
    }

    private fun similarTo(id: String, vararg ids: String, source: String = "image") =
        coEvery { repo.getSimilarMemes(id, source) } returns Result.success(ids.map(::meme))

    /** A repository call that answers even after its coroutine was cancelled. */
    private suspend fun <T> CompletableDeferred<T>.awaitIgnoringCancel(): T = withContext(NonCancellable) { await() }

    @Test
    fun `a pending error and save message outlive a swipe, and the similar source stays`() {
        coEvery { repo.markFlagged("m1") } returns Result.failure(RuntimeException("boom"))
        stubGallery()
        val vm = viewModel()
        vm.attach(listOfIds("m1", "m2"))
        vm.setSimilarSource("description")
        vm.toggleFlagged()

        vm.show("m2")

        assertEquals("boom", vm.state.value.error)
        assertEquals("description", vm.state.value.similarSource)
        coVerify { repo.getSimilarMemes("m2", "description") }
    }

    @Test
    fun `a save success not shown yet outlives a swipe`() = runTest {
        stubGallery()
        val vm = viewModel()
        vm.attach(listOfIds("m1", "m2"))
        vm.saveToGallery(mockk<Context>())
        withContext(Dispatchers.Default) { withTimeout(10_000) { vm.state.first { it.saveSuccess } } }

        vm.show("m2")

        assertTrue(vm.state.value.saveSuccess)
    }

    @Test
    fun `a swipe drops the contributor context and sheet and fetches the new ones`() {
        coEvery { contributions.context("m1") } returns Outcome.Ok(ContributionContextView("note", null, null))
        coEvery { contributions.context("m2") } returns Outcome.NetworkError
        val vm = viewModel()
        vm.attach(listOfIds("m1", "m2"))
        vm.setContributeVisible(true)
        vm.openNoteSheet()

        vm.show("m2")

        assertNull(vm.state.value.contribute.sheet)
        assertNull(vm.state.value.contribute.context)
        coVerify { contributions.context("m2") }
    }

    @Test
    fun `the sent message is still there after a swipe`() {
        coEvery { contributions.context(any()) } returns Outcome.Ok(ContributionContextView("note", null, null))
        coEvery { contributions.suggestNote("m1", any()) } returns Outcome.Ok(mockk(relaxed = true))
        val vm = viewModel()
        vm.attach(listOfIds("m1", "m2"))
        vm.setContributeVisible(true)
        vm.openNoteSheet()
        vm.onNoteTextChange("text")
        vm.sendNote()

        vm.show("m2")

        assertEquals(SuggestionTexts.SENT, vm.state.value.contribute.message)
    }

    @Test
    fun `late details of the previous image are ignored even when the call was not cancelled`() {
        val lateMeme = CompletableDeferred<Result<Meme>>()
        val lateSimilar = CompletableDeferred<Result<List<Meme>>>()
        val lateDescriptions = CompletableDeferred<Result<List<ImageDescription>>>()
        coEvery { repo.getMeme("m1") } coAnswers { lateMeme.awaitIgnoringCancel() }
        coEvery { repo.getSimilarMemes("m1", "image") } coAnswers { lateSimilar.awaitIgnoringCancel() }
        coEvery { repo.getDescriptions("m1") } coAnswers { lateDescriptions.awaitIgnoringCancel() }
        val vm = viewModel()
        vm.attach(listOfIds("m1", "m2"))
        vm.show("m2")

        lateMeme.complete(Result.success(meme("m1")))
        lateSimilar.complete(Result.success(listOf(meme("old"))))
        lateDescriptions.complete(Result.success(listOf(ImageDescription("k", "old", "model", "t"))))

        assertEquals("m2", vm.state.value.meme?.id)
        assertEquals(emptyList<Meme>(), vm.state.value.similarMemes)
        assertEquals(emptyList<ImageDescription>(), vm.state.value.descriptions)
    }

    @Test
    fun `a similar request replaced by another source is ignored`() {
        val late = CompletableDeferred<Result<List<Meme>>>()
        coEvery { repo.getSimilarMemes("m1", "image") } coAnswers { late.awaitIgnoringCancel() }
        similarTo("m1", "d1", source = "description")
        val vm = viewModel()

        vm.setSimilarSource("description")
        late.complete(Result.success(listOf(meme("v1"))))

        assertEquals(listOf("d1"), vm.state.value.similarMemes.map { it.id })
    }

    @Test
    fun `settling on the image already shown does not load it again`() {
        val vm = viewModel()
        vm.attach(listOfIds("m1", "m2"))

        vm.show("m1")

        coVerify(exactly = 1) { repo.getMeme("m1") }
    }

    @Test
    fun `the same list state emitted again does not ask for another page`() {
        val results = MutableSharedFlow<ResultListState>(replay = 1)
        var calls = 0
        val list = object : ResultList {
            override val results = results
            override fun loadMore() {
                calls++
            }
        }
        val state = ResultListState(listOf(ResultItem.of("m1")), hasNext = true)
        results.tryEmit(state)
        val vm = viewModel()
        vm.attach(list)

        results.tryEmit(state.copy())

        assertEquals(1, calls)
    }

    @Test
    fun `a list no longer attached is ignored`() {
        val first = listOfIds("m1", "m2")
        val vm = viewModel()
        vm.attach(first)
        vm.attach(listOfIds("m1", "m3"))

        first.results.value = ResultListState(listOf("m1", "m4").map(ResultItem::of))

        assertEquals(listOf("m1", "m3"), vm.state.value.pages.map { it.id })
    }

    @Test
    fun `feedback answered after a swipe leaves the new image's descriptions`() {
        val answer = CompletableDeferred<Result<DescriptionFeedbackResponse>>()
        coEvery { repo.setDescriptionFeedback("m1", "k", "up") } coAnswers { answer.await() }
        coEvery { repo.getDescriptions("m2") } returns Result.success(listOf(ImageDescription("k", "new", "model", "t")))
        val vm = viewModel()
        vm.attach(listOfIds("m1", "m2"))

        vm.setDescriptionFeedback("k", "up")
        vm.show("m2")
        answer.complete(Result.success(DescriptionFeedbackResponse("up")))

        assertNull(vm.state.value.descriptions.single().feedback)
    }

    @Test
    fun `one of two saves finishing leaves the other image busy`() = runTest {
        stubGallery()
        val first = CompletableDeferred<Result<ResponseBody>>()
        val second = CompletableDeferred<Result<ResponseBody>>()
        coEvery { repo.downloadImage("m1") } coAnswers { first.await() }
        coEvery { repo.downloadImage("m2") } coAnswers { second.await() }
        val vm = viewModel()
        vm.attach(listOfIds("m1", "m2"))
        vm.saveToGallery(mockk<Context>())
        vm.show("m2")
        vm.saveToGallery(mockk<Context>())

        first.complete(Result.success(imageBody()))
        withContext(Dispatchers.Default) { withTimeout(10_000) { vm.state.first { it.saveSuccess } } }

        assertTrue(vm.state.value.isSaving)
    }

    @Test
    fun `a save from a similar list sends no search id`() {
        stubGallery()
        similarTo("m1", "s1")
        val vm = MemeDetailViewModel(
            SavedStateHandle(mapOf("memeId" to "m1", "searchId" to "s9")), repo, envRepo, contributions
        )
        vm.attach(listOfIds("m1", searchId = "s9"))

        vm.openSimilar("s1")
        vm.saveToGallery(mockk<Context>())

        coVerify(timeout = 5_000) { repo.recordSave("s1", null) }
    }

    @Test
    fun `a save keeps the search id it started with`() {
        stubGallery()
        val download = CompletableDeferred<Result<ResponseBody>>()
        coEvery { repo.downloadImage("m1") } coAnswers { download.await() }
        similarTo("m1", "s1")
        val vm = viewModel()
        vm.attach(listOfIds("m1", searchId = "s9"))

        vm.saveToGallery(mockk<Context>())
        vm.openSimilar("s1")
        download.complete(Result.success(imageBody()))

        coVerify(timeout = 5_000) { repo.recordSave("m1", "s9") }
    }

    @Test
    fun `an unknown similar id changes nothing`() {
        similarTo("m1", "s1")
        val vm = viewModel()
        vm.attach(listOfIds("m1", "m2"))

        vm.openSimilar("nope")

        assertEquals(listOf("m1", "m2"), vm.state.value.pages.map { it.id })
        assertTrue(vm.state.value.fromList)
    }

    @Test
    fun `restored from a search, the image is alone and keeps its search id`() {
        stubGallery()
        val saved = SavedStateHandle(mapOf("memeId" to "m1", "searchId" to "original"))
        MemeDetailViewModel(saved, repo, envRepo, contributions)
        val restored = MemeDetailViewModel(saved, repo, envRepo, contributions)

        restored.attach(listOfIds("m1", "m2", searchId = "other"))
        restored.saveToGallery(mockk<Context>())

        assertEquals(listOf("m1"), restored.state.value.pages.map { it.id })
        assertFalse(restored.state.value.fromList)
        coVerify(timeout = 5_000) { repo.recordSave("m1", "original") }
    }

    @Test
    fun `restored without a search, the list is swiped again`() {
        val saved = SavedStateHandle(mapOf("memeId" to "m1"))
        MemeDetailViewModel(saved, repo, envRepo, contributions)
        val restored = MemeDetailViewModel(saved, repo, envRepo, contributions)

        restored.attach(listOfIds("m1", "m2"))

        assertTrue(restored.state.value.fromList)
    }

    @Test
    fun `restored in a similar list, the list underneath is not attached`() {
        similarTo("m1", "s1")
        val vm = viewModel()
        vm.attach(listOfIds("m1"))
        vm.openSimilar("s1")

        val restored = viewModel()
        restored.attach(listOfIds("s1", "m2", searchId = "s9"))

        assertEquals(listOf("s1"), restored.state.value.pages.map { it.id })
        assertFalse(restored.state.value.fromList)
    }
}
