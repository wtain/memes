package com.memebrowser.app.ui.detail

import android.util.Log
import androidx.lifecycle.SavedStateHandle
import com.memebrowser.app.data.contributions.ContributionContextView
import com.memebrowser.app.data.contributions.ContributionKind
import com.memebrowser.app.data.contributions.ContributionView
import com.memebrowser.app.data.contributions.ContributionsRepository
import com.memebrowser.app.data.contributions.Decision
import com.memebrowser.app.data.contributions.DecisionResult
import com.memebrowser.app.data.contributions.Outcome
import com.memebrowser.app.data.repository.EnvironmentRepository
import com.memebrowser.app.data.repository.MemeRepository
import com.memebrowser.app.util.MainDispatcherRule
import com.memebrowser.app.util.fakeMeme
import io.mockk.coEvery
import io.mockk.coVerify
import io.mockk.every
import io.mockk.mockk
import io.mockk.mockkStatic
import io.mockk.unmockkStatic
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.test.runTest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test

/** The contributor actions of the meme screen (A7b Task 4, D12/D4/D18). */
@OptIn(ExperimentalCoroutinesApi::class)
class MemeDetailContributeTest {

    @get:Rule
    val mainDispatcherRule = MainDispatcherRule()

    private val memeId = "11111111-2222-3333-4444-555555555555"
    private val otherId = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    private val secretText = "SECRET-NOTE-TEXT-3e7d"
    private val secretComment = "SECRET-FLAG-COMMENT-8b20"

    private val repo = mockk<MemeRepository>(relaxed = true)
    private val envRepo = mockk<EnvironmentRepository>(relaxed = true)
    private val contributions = mockk<ContributionsRepository>()
    private val logged = mutableListOf<String>()

    private fun row(kind: ContributionKind, payload: Map<String, String>, decision: Decision? = null) =
        ContributionView("c-1", kind, memeId, "pending", "t", "t", payload, decision)

    private val reviewed = Decision(DecisionResult.UNKNOWN, null, "t")

    @Before
    fun setUp() {
        every { envRepo.selectedEnvironmentName } returns flowOf("TestCollection")
        coEvery { repo.getMeme(memeId) } returns Result.success(fakeMeme.copy(id = memeId))
        coEvery { repo.getSimilarMemes(memeId, "image") } returns Result.success(emptyList())
        coEvery { repo.getDescriptions(memeId) } returns Result.success(emptyList())
        coEvery { contributions.context(memeId) } returns Outcome.Ok(ContributionContextView("Live note", null, null))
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

    private fun viewModel() = MemeDetailViewModel(SavedStateHandle(mapOf("memeId" to memeId)), repo, envRepo, contributions)

    private fun MemeDetailViewModel.contribute() = state.value.contribute

    private fun MemeDetailViewModel.noteSheet() = contribute().sheet as NoteSheetState

    private fun MemeDetailViewModel.flagSheet() = contribute().sheet as FlagSheetState

    private fun active(): MemeDetailViewModel = viewModel().also { it.setContributeVisible(true) }

    // --- visibility and context ---

    @Test
    fun `without contribute nothing is fetched and no action shows`() = runTest {
        val vm = viewModel()
        vm.setContributeVisible(false)
        assertFalse(vm.contribute().showActions)
        coVerify(exactly = 0) { contributions.context(any()) }
    }

    @Test
    fun `with contribute the context is fetched and the actions show`() = runTest {
        val vm = active()
        assertTrue(vm.contribute().showActions)
        assertTrue(vm.contribute().actionsEnabled)
        coVerify(exactly = 1) { contributions.context(memeId) }
    }

    @Test
    fun `the actions wait for the context`() = runTest {
        coEvery { contributions.context(memeId) } returns Outcome.NetworkError
        val vm = active()
        assertTrue(vm.contribute().showActions)
        assertFalse(vm.contribute().actionsEnabled)
        vm.openNoteSheet()
        assertNull(vm.contribute().sheet)
    }

    @Test
    fun `a meme that is gone hides the actions`() = runTest {
        coEvery { contributions.context(memeId) } returns Outcome.Refused(Outcome.NOT_FOUND)
        val vm = active()
        assertFalse(vm.contribute().showActions)
    }

    @Test
    fun `a role refusal of the context hides the actions`() = runTest {
        coEvery { contributions.context(memeId) } returns Outcome.NotAllowed
        val vm = active()
        assertFalse(vm.contribute().showActions)
    }

    @Test
    fun `losing contribute closes the sheet and drops the context`() = runTest {
        val vm = active()
        vm.openNoteSheet()
        vm.setContributeVisible(false)
        assertNull(vm.contribute().sheet)
        assertNull(vm.contribute().context)
        assertFalse(vm.contribute().showActions)
    }

    // --- note sheet ---

    @Test
    fun `note sheet prefills the live note without a hint`() = runTest {
        val vm = active()
        vm.openNoteSheet()
        assertEquals("Live note", vm.noteSheet().text)
        assertNull(vm.noteSheet().hint)
    }

    @Test
    fun `an open pending note is prefilled and replaced`() = runTest {
        coEvery { contributions.context(memeId) } returns
            Outcome.Ok(ContributionContextView("Live note", row(ContributionKind.NOTE, mapOf("text" to "My pending")), null))
        val vm = active()
        vm.openNoteSheet()
        assertEquals("My pending", vm.noteSheet().text)
        assertEquals(SheetHint.REPLACES, vm.noteSheet().hint)
        assertEquals("You already suggested a note. Sending again replaces it.", noteHintText(vm.noteSheet().hint))
    }

    @Test
    fun `a reviewed pending note is not replaced and not prefilled`() = runTest {
        coEvery { contributions.context(memeId) } returns
            Outcome.Ok(ContributionContextView("Live note", row(ContributionKind.NOTE, mapOf("text" to "Old"), reviewed), null))
        val vm = active()
        vm.openNoteSheet()
        assertEquals("Live note", vm.noteSheet().text)
        assertEquals(SheetHint.REVIEWED, vm.noteSheet().hint)
        assertEquals("Your last suggestion was reviewed. A new one will be reviewed separately.", noteHintText(vm.noteSheet().hint))
    }

    @Test
    fun `an empty or too long note cannot be sent`() = runTest {
        val vm = active()
        vm.openNoteSheet()
        vm.onNoteTextChange("   ")
        assertFalse(vm.noteSheet().canSend)
        vm.onNoteTextChange("x".repeat(1001))
        assertTrue(vm.noteSheet().tooLong)
        assertFalse(vm.noteSheet().canSend)
        vm.sendNote()
        coVerify(exactly = 0) { contributions.suggestNote(any(), any()) }
        vm.onNoteTextChange("x".repeat(1000))
        assertTrue(vm.noteSheet().canSend)
    }

    @Test
    fun `a sent note closes the sheet, says so and reloads the context`() = runTest {
        coEvery { contributions.suggestNote(memeId, "New note") } returns Outcome.Ok(row(ContributionKind.NOTE, mapOf("text" to "New note")))
        val vm = active()
        vm.openNoteSheet()
        vm.onNoteTextChange("New note")
        vm.sendNote()
        assertNull(vm.contribute().sheet)
        assertEquals("Suggestion sent.", vm.contribute().message)
        coVerify(exactly = 2) { contributions.context(memeId) }
        vm.dismissContributeMessage()
        assertNull(vm.contribute().message)
    }

    @Test
    fun `a network error keeps the text and asks to try again`() = runTest {
        coEvery { contributions.suggestNote(memeId, any()) } returns Outcome.NetworkError
        val vm = active()
        vm.openNoteSheet()
        vm.onNoteTextChange("Keep me")
        vm.sendNote()
        assertEquals("Keep me", vm.noteSheet().text)
        assertEquals("Couldn't send. Try again.", vm.noteSheet().error)
        assertFalse(vm.noteSheet().sending)
        assertTrue(vm.noteSheet().canSend)
    }

    @Test
    fun `any 429 reads as the daily limit`() = runTest {
        coEvery { contributions.suggestNote(memeId, any()) } returns Outcome.Refused(Outcome.RATE_LIMITED, 20)
        val vm = active()
        vm.openNoteSheet()
        vm.sendNote()
        assertEquals("Daily limit reached.", vm.noteSheet().error)
        coEvery { contributions.suggestNote(memeId, any()) } returns Outcome.Refused(Outcome.DAILY_CAP)
        vm.sendNote()
        assertEquals("Daily limit reached.", vm.noteSheet().error)
    }

    @Test
    fun `a refusal code shows its text, an unknown one the generic text`() = runTest {
        coEvery { contributions.suggestNote(memeId, any()) } returns Outcome.Refused("bad_text")
        val vm = active()
        vm.openNoteSheet()
        vm.sendNote()
        assertEquals("That text is not acceptable.", vm.noteSheet().error)
        coEvery { contributions.suggestNote(memeId, any()) } returns Outcome.Refused(Outcome.GENERIC)
        vm.sendNote()
        assertEquals("Something went wrong.", vm.noteSheet().error)
    }

    @Test
    fun `a role refusal closes the sheet, hides the actions and says why`() = runTest {
        coEvery { contributions.suggestNote(memeId, any()) } returns Outcome.NotAllowed
        val vm = active()
        vm.openNoteSheet()
        vm.sendNote()
        assertNull(vm.contribute().sheet)
        assertFalse(vm.contribute().showActions)
        assertEquals("Suggestions are not available for your account.", vm.contribute().message)
    }

    @Test
    fun `signed out closes the sheet and asks to sign in`() = runTest {
        coEvery { contributions.suggestNote(memeId, any()) } returns Outcome.SignedOut
        val vm = active()
        vm.openNoteSheet()
        vm.sendNote()
        assertNull(vm.contribute().sheet)
        assertEquals("Please sign in again.", vm.contribute().message)
    }

    // --- flag sheet ---

    @Test
    fun `flag sheet starts empty without a hint`() = runTest {
        val vm = active()
        vm.openFlagSheet()
        assertNull(vm.flagSheet().reason)
        assertNull(vm.flagSheet().hint)
        assertFalse(vm.flagSheet().canSend)
    }

    @Test
    fun `an open pending flag is prefilled and replaced`() = runTest {
        val pending = row(ContributionKind.FLAG, mapOf("reason" to "duplicate", "comment" to "same", "duplicateOf" to otherId))
        coEvery { contributions.context(memeId) } returns Outcome.Ok(ContributionContextView(null, null, pending))
        val vm = active()
        vm.openFlagSheet()
        assertEquals("duplicate", vm.flagSheet().reason)
        assertEquals("same", vm.flagSheet().comment)
        assertEquals(otherId, vm.flagSheet().otherMeme)
        assertEquals(SheetHint.REPLACES, vm.flagSheet().hint)
        assertEquals("You already suggested a flag. Sending again replaces it.", flagHintText(vm.flagSheet().hint))
    }

    @Test
    fun `a reviewed pending flag is not prefilled`() = runTest {
        val pending = row(ContributionKind.FLAG, mapOf("reason" to "offensive"), reviewed)
        coEvery { contributions.context(memeId) } returns Outcome.Ok(ContributionContextView(null, null, pending))
        val vm = active()
        vm.openFlagSheet()
        assertNull(vm.flagSheet().reason)
        assertEquals(SheetHint.REVIEWED, vm.flagSheet().hint)
    }

    @Test
    fun `other needs a comment and the comment is at most 300`() = runTest {
        val vm = active()
        vm.openFlagSheet()
        vm.onFlagReasonChange("other")
        assertFalse(vm.flagSheet().canSend)
        vm.onFlagCommentChange("   ")
        assertFalse(vm.flagSheet().canSend)
        vm.onFlagCommentChange("why")
        assertTrue(vm.flagSheet().canSend)
        vm.onFlagCommentChange("x".repeat(301))
        assertFalse(vm.flagSheet().canSend)
    }

    @Test
    fun `a duplicate needs the other meme`() = runTest {
        val vm = active()
        vm.openFlagSheet()
        vm.onFlagReasonChange("duplicate")
        assertFalse(vm.flagSheet().canSend)
        vm.onFlagOtherChange("https://memes.example/memes/$otherId")
        assertTrue(vm.flagSheet().canSend)
    }

    @Test
    fun `an invalid meme address is refused and nothing is sent`() = runTest {
        val vm = active()
        vm.openFlagSheet()
        vm.onFlagReasonChange("duplicate")
        vm.onFlagOtherChange("https://memes.example/memes/not-an-id")
        vm.sendFlag()
        assertEquals("That meme address is not valid.", vm.flagSheet().error)
        coVerify(exactly = 0) { contributions.suggestFlag(any(), any(), any(), any()) }
    }

    @Test
    fun `a duplicate sends the parsed lowercased id and the trimmed comment`() = runTest {
        coEvery { contributions.suggestFlag(any(), any(), any(), any()) } returns
            Outcome.Ok(row(ContributionKind.FLAG, mapOf("reason" to "duplicate")))
        val vm = active()
        vm.openFlagSheet()
        vm.onFlagReasonChange("duplicate")
        vm.onFlagOtherChange("  https://memes.example/memes/${otherId.uppercase()}?x=1#top ")
        vm.onFlagCommentChange("  same one  ")
        vm.sendFlag()
        coVerify(exactly = 1) { contributions.suggestFlag(memeId, "duplicate", "same one", otherId) }
        assertNull(vm.contribute().sheet)
        assertEquals("Suggestion sent.", vm.contribute().message)
    }

    @Test
    fun `another reason sends no duplicate`() = runTest {
        coEvery { contributions.suggestFlag(any(), any(), any(), any()) } returns
            Outcome.Ok(row(ContributionKind.FLAG, mapOf("reason" to "offensive")))
        val vm = active()
        vm.openFlagSheet()
        vm.onFlagReasonChange("duplicate")
        vm.onFlagOtherChange(otherId)
        vm.onFlagReasonChange("offensive")
        vm.sendFlag()
        coVerify(exactly = 1) { contributions.suggestFlag(memeId, "offensive", null, null) }
    }

    @Test
    fun `a flag network error keeps everything`() = runTest {
        coEvery { contributions.suggestFlag(any(), any(), any(), any()) } returns Outcome.NetworkError
        val vm = active()
        vm.openFlagSheet()
        vm.onFlagReasonChange("other")
        vm.onFlagCommentChange("because")
        vm.sendFlag()
        assertEquals("other", vm.flagSheet().reason)
        assertEquals("because", vm.flagSheet().comment)
        assertEquals("Couldn't send. Try again.", vm.flagSheet().error)
    }

    @Test
    fun `closing the sheet keeps nothing`() = runTest {
        val vm = active()
        vm.openNoteSheet()
        vm.onNoteTextChange("draft")
        vm.closeSheet()
        assertNull(vm.contribute().sheet)
    }

    @Test
    fun `nothing of the note or comment is logged`() = runTest {
        coEvery { contributions.suggestNote(memeId, any()) } returns Outcome.NetworkError
        coEvery { contributions.suggestFlag(any(), any(), any(), any()) } returns Outcome.Refused(Outcome.GENERIC)
        val vm = active()
        vm.openNoteSheet()
        vm.onNoteTextChange(secretText)
        vm.sendNote()
        vm.closeSheet()
        vm.openFlagSheet()
        vm.onFlagReasonChange("other")
        vm.onFlagCommentChange(secretComment)
        vm.sendFlag()
        assertTrue(logged.none { it.contains(secretText) || it.contains(secretComment) })
        assertFalse(vm.state.value.contribute.toString().contains(secretText))
    }

    // --- final review fixes: a send in flight, and a failed reload after a send ---

    @Test
    fun `dismissing the sheet while sending keeps it, and the late failure is shown`() = runTest {
        val answer = kotlinx.coroutines.CompletableDeferred<Outcome<ContributionView>>()
        coEvery { contributions.suggestNote(memeId, "New note") } coAnswers { answer.await() }
        val vm = active()
        vm.openNoteSheet()
        vm.onNoteTextChange("New note")
        vm.sendNote()
        assertTrue(vm.noteSheet().sending)
        vm.closeSheet()
        assertTrue(vm.contribute().sheet is NoteSheetState) // ignored while sending
        answer.complete(Outcome.NetworkError)
        assertEquals("Couldn't send. Try again.", vm.noteSheet().error)
        assertFalse(vm.noteSheet().sending)
        vm.closeSheet()
        assertNull(vm.contribute().sheet)
    }

    @Test
    fun `reopening a sheet while sending is refused, so no second send`() = runTest {
        val answer = kotlinx.coroutines.CompletableDeferred<Outcome<ContributionView>>()
        coEvery { contributions.suggestNote(memeId, any()) } coAnswers { answer.await() }
        val vm = active()
        vm.openNoteSheet()
        vm.onNoteTextChange("New note")
        vm.sendNote()
        vm.openNoteSheet()
        assertTrue(vm.noteSheet().sending)
        vm.openFlagSheet()
        assertTrue(vm.contribute().sheet is NoteSheetState)
        vm.sendNote()
        coVerify(exactly = 1) { contributions.suggestNote(any(), any()) }
        answer.complete(Outcome.NetworkError)
    }

    @Test
    fun `a failed context reload after a send clears the context and disables the actions`() = runTest {
        var calls = 0
        coEvery { contributions.context(memeId) } answers {
            calls++
            if (calls == 1) Outcome.Ok(ContributionContextView("Live note", null, null)) else Outcome.NetworkError
        }
        coEvery { contributions.suggestNote(memeId, "New note") } returns Outcome.Ok(row(ContributionKind.NOTE, mapOf("text" to "New note")))
        val vm = active()
        vm.openNoteSheet()
        vm.onNoteTextChange("New note")
        vm.sendNote()
        assertEquals(2, calls)
        assertNull(vm.contribute().context)
        assertFalse(vm.contribute().actionsEnabled)
        assertTrue(vm.contribute().showActions)
    }
}
