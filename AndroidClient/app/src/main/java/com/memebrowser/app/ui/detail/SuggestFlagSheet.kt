package com.memebrowser.app.ui.detail

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import com.memebrowser.app.data.contributions.ContributionContextView
import com.memebrowser.app.ui.suggestions.SuggestionTexts
import com.memebrowser.app.ui.theme.MemeBrowserTheme

/**
 * The "Suggest a flag" sheet's state (D12). [reason] is a wire value of [SuggestionTexts.FLAG_REASONS] or null; the
 * comment is required for "Other" and at most 300 characters; "Duplicate" needs [otherMeme] (an address or an id, read
 * by `parseMemeId` when sending). Drafts survive a failed send and are never printed.
 */
data class FlagSheetState(
    val reason: String?,
    val comment: String,
    val otherMeme: String,
    val hint: SheetHint?,
    val sending: Boolean = false,
    val error: String? = null,
) : SuggestSheet {
    val commentTooLong: Boolean get() = comment.length > SuggestionTexts.COMMENT_MAX_CHARS
    val canSend: Boolean
        get() = !sending &&
            reason != null &&
            !(reason == SuggestionTexts.REASON_OTHER && comment.isBlank()) &&
            !(reason == SuggestionTexts.REASON_DUPLICATE && otherMeme.isBlank()) &&
            !commentTooLong

    override fun toString(): String = "FlagSheetState(reason=$reason, hint=$hint, sending=$sending)"

    companion object {
        private val KNOWN_REASONS = SuggestionTexts.FLAG_REASONS.map { it.first }.toSet()

        /** Same rule as the note: only an undecided pending flag is prefilled and replaced. */
        fun from(context: ContributionContextView): FlagSheetState {
            val pending = context.pendingFlag
            val open = pending?.takeIf { !it.isDecided }
            return FlagSheetState(
                reason = open?.payload?.get("reason")?.takeIf { it in KNOWN_REASONS },
                comment = open?.payload?.get("comment").orEmpty(),
                otherMeme = open?.payload?.get("duplicateOf").orEmpty(),
                hint = when {
                    open != null -> SheetHint.REPLACES
                    pending != null -> SheetHint.REVIEWED
                    else -> null
                },
            )
        }
    }
}

fun flagHintText(hint: SheetHint?): String? = when (hint) {
    SheetHint.REPLACES -> SuggestionTexts.FLAG_REPLACES
    SheetHint.REVIEWED -> SuggestionTexts.REVIEWED
    null -> null
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SuggestFlagSheet(
    state: FlagSheetState,
    onReasonChange: (String) -> Unit,
    onCommentChange: (String) -> Unit,
    onOtherChange: (String) -> Unit,
    onSend: () -> Unit,
    onDismiss: () -> Unit,
) {
    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
    ) {
        SuggestFlagContent(state, onReasonChange, onCommentChange, onOtherChange, onSend, onDismiss)
    }
}

/** The sheet's body, stateless (previews and Compose tests use it without the sheet). */
@Composable
fun SuggestFlagContent(
    state: FlagSheetState,
    onReasonChange: (String) -> Unit,
    onCommentChange: (String) -> Unit,
    onOtherChange: (String) -> Unit,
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
            .testTag("suggest_flag_sheet"),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(SuggestionTexts.SUGGEST_FLAG, style = MaterialTheme.typography.titleMedium)
        flagHintText(state.hint)?.let {
            Text(it, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.testTag("suggest_flag_hint"))
        }
        Text(SuggestionTexts.REASON_LABEL, style = MaterialTheme.typography.labelLarge)
        Column(Modifier.selectableGroup()) {
            for ((value, label) in SuggestionTexts.FLAG_REASONS) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .selectable(
                            selected = state.reason == value,
                            enabled = !state.sending,
                            role = Role.RadioButton,
                            onClick = { onReasonChange(value) },
                        )
                        .padding(vertical = 4.dp)
                        .testTag("flag_reason_$value"),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    RadioButton(selected = state.reason == value, onClick = null)
                    Text(label, modifier = Modifier.padding(start = 8.dp))
                }
            }
        }
        if (state.reason == SuggestionTexts.REASON_DUPLICATE) {
            OutlinedTextField(
                value = state.otherMeme,
                onValueChange = onOtherChange,
                label = { Text(SuggestionTexts.OTHER_MEME_LABEL) },
                singleLine = true,
                enabled = !state.sending,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Next),
                modifier = Modifier
                    .fillMaxWidth()
                    .testTag("suggest_flag_other"),
            )
        }
        OutlinedTextField(
            value = state.comment,
            onValueChange = onCommentChange,
            label = { Text(SuggestionTexts.COMMENT_LABEL) },
            minLines = 2,
            maxLines = 6,
            isError = state.commentTooLong,
            enabled = !state.sending,
            modifier = Modifier
                .fillMaxWidth()
                .testTag("suggest_flag_comment"),
        )
        Text(
            SuggestionTexts.counter(state.comment.length, SuggestionTexts.COMMENT_MAX_CHARS),
            style = MaterialTheme.typography.bodySmall,
            color = if (state.commentTooLong) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
        )
        state.error?.let { SheetError(it, "suggest_flag_error") }
        SheetButtons(canSend = state.canSend, onSend = onSend, onCancel = onCancel, sendTag = "suggest_flag_send")
    }
}

@Preview(showBackground = true)
@Composable
private fun SuggestFlagDuplicatePreview() {
    MemeBrowserTheme {
        SuggestFlagContent(
            FlagSheetState(
                reason = SuggestionTexts.REASON_DUPLICATE,
                comment = "",
                otherMeme = "https://memes.example/memes/not-an-id",
                hint = SheetHint.REPLACES,
                error = SuggestionTexts.BAD_ADDRESS,
            ),
            onReasonChange = {},
            onCommentChange = {},
            onOtherChange = {},
            onSend = {},
            onCancel = {},
        )
    }
}

@Preview(showBackground = true)
@Composable
private fun SuggestFlagEmptyPreview() {
    MemeBrowserTheme {
        SuggestFlagContent(
            FlagSheetState(reason = null, comment = "", otherMeme = "", hint = null),
            onReasonChange = {},
            onCommentChange = {},
            onOtherChange = {},
            onSend = {},
            onCancel = {},
        )
    }
}
