package com.memebrowser.app.ui.detail

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import com.memebrowser.app.data.contributions.ContributionContextView
import com.memebrowser.app.ui.suggestions.SuggestionTexts
import com.memebrowser.app.ui.theme.MemeBrowserTheme

/**
 * The "Suggest a note" sheet's state (D12). [text] is the user's draft: it survives a failed send so nothing is lost
 * (Review Focus 3) and is never printed.
 */
data class NoteSheetState(
    val text: String,
    val hint: SheetHint?,
    val sending: Boolean = false,
    val error: String? = null,
) : SuggestSheet {
    val tooLong: Boolean get() = text.length > SuggestionTexts.NOTE_MAX_CHARS
    val canSend: Boolean get() = !sending && text.isNotBlank() && !tooLong

    override fun toString(): String = "NoteSheetState(length=${text.length}, hint=$hint, sending=$sending)"

    companion object {
        /**
         * The caller's pending note is "open" only while undecided: then it is prefilled and replaced. A decided one is
         * settled (A5): the live note is prefilled and the "reviewed" hint shows.
         */
        fun from(context: ContributionContextView): NoteSheetState {
            val pending = context.pendingNote
            val open = pending?.takeIf { !it.isDecided }
            return NoteSheetState(
                text = open?.payload?.get("text") ?: context.note.orEmpty(),
                hint = when {
                    open != null -> SheetHint.REPLACES
                    pending != null -> SheetHint.REVIEWED
                    else -> null
                },
            )
        }
    }
}

fun noteHintText(hint: SheetHint?): String? = when (hint) {
    SheetHint.REPLACES -> SuggestionTexts.NOTE_REPLACES
    SheetHint.REVIEWED -> SuggestionTexts.REVIEWED
    null -> null
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SuggestNoteSheet(
    state: NoteSheetState,
    onTextChange: (String) -> Unit,
    onSend: () -> Unit,
    onDismiss: () -> Unit,
) {
    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
    ) {
        SuggestNoteContent(state, onTextChange, onSend, onDismiss)
    }
}

/** The sheet's body, stateless (previews and Compose tests use it without the sheet). */
@Composable
fun SuggestNoteContent(
    state: NoteSheetState,
    onTextChange: (String) -> Unit,
    onSend: () -> Unit,
    onCancel: () -> Unit,
) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .verticalScroll(rememberScrollState())
            .imePadding()
            .padding(horizontal = 16.dp)
            .padding(bottom = 24.dp)
            .testTag("suggest_note_sheet"),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(SuggestionTexts.SUGGEST_NOTE, style = MaterialTheme.typography.titleMedium)
        noteHintText(state.hint)?.let {
            Text(it, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.testTag("suggest_note_hint"))
        }
        OutlinedTextField(
            value = state.text,
            onValueChange = onTextChange,
            label = { Text(SuggestionTexts.NOTE_LABEL) },
            minLines = 4,
            maxLines = 10,
            isError = state.tooLong,
            enabled = !state.sending,
            modifier = Modifier
                .fillMaxWidth()
                .testTag("suggest_note_text"),
        )
        Text(
            SuggestionTexts.counter(state.text.length, SuggestionTexts.NOTE_MAX_CHARS),
            style = MaterialTheme.typography.bodySmall,
            color = if (state.tooLong) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.testTag("suggest_note_counter"),
        )
        if (state.tooLong) {
            Text(
                SuggestionTexts.tooLong(SuggestionTexts.NOTE_MAX_CHARS),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.error,
            )
        }
        state.error?.let { SheetError(it, "suggest_note_error") }
        SheetButtons(canSend = state.canSend, onSend = onSend, onCancel = onCancel, sendTag = "suggest_note_send")
    }
}

@Composable
internal fun SheetError(text: String, tag: String) {
    Text(
        text,
        color = MaterialTheme.colorScheme.error,
        style = MaterialTheme.typography.bodyMedium,
        modifier = Modifier
            .semantics { liveRegion = LiveRegionMode.Polite }
            .testTag(tag),
    )
}

@Composable
internal fun SheetButtons(canSend: Boolean, onSend: () -> Unit, onCancel: () -> Unit, sendTag: String) {
    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, androidx.compose.ui.Alignment.End)) {
        TextButton(onClick = onCancel) { Text(SuggestionTexts.CANCEL) }
        Button(onClick = onSend, enabled = canSend, modifier = Modifier.testTag(sendTag)) { Text(SuggestionTexts.SEND) }
    }
}

@Preview(showBackground = true)
@Composable
private fun SuggestNoteReplacePreview() {
    MemeBrowserTheme {
        SuggestNoteContent(
            NoteSheetState("A cat that refuses to move.", SheetHint.REPLACES, error = SuggestionTexts.SEND_FAILED),
            onTextChange = {},
            onSend = {},
            onCancel = {},
        )
    }
}

@Preview(showBackground = true)
@Composable
private fun SuggestNoteReviewedPreview() {
    MemeBrowserTheme {
        SuggestNoteContent(NoteSheetState("", SheetHint.REVIEWED), onTextChange = {}, onSend = {}, onCancel = {})
    }
}
