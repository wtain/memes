package com.memebrowser.app.ui.sync

import com.memebrowser.app.data.album.AlbumKey
import com.memebrowser.app.data.album.ChangeAlbumPlan
import com.memebrowser.app.data.album.MediaAccess
import com.memebrowser.app.data.album.ScanFailure
import com.memebrowser.app.data.album.ScanState
import com.memebrowser.app.data.sync.SyncEngine
import com.memebrowser.app.data.sync.SyncError
import com.memebrowser.app.data.sync.SyncState
import com.memebrowser.app.data.sync.SyncSummary
import com.memebrowser.app.data.sync.WaitReason
import com.memebrowser.app.data.sync.isActive
import com.memebrowser.app.data.tracker.AlbumSelection
import com.memebrowser.app.data.tracker.RejectionReasons
import com.memebrowser.app.data.tracker.SupportedImages
import com.memebrowser.app.data.tracker.TrackerCounts
import java.text.DateFormat
import java.util.Date
import java.util.Locale

/** Pure mapping of tracker, scan and sync state to what the sync screen shows. No Android types, unit-tested. */

/** Formats an epoch-ms instant as a wall-clock time; injected so tests do not depend on the time zone. */
typealias TimeFormatter = (Long) -> String

/** Follows the device's locale and 12h/24h convention (java.text only, no Android types). */
val DefaultTimeFormatter: TimeFormatter = { at ->
    DateFormat.getTimeInstance(DateFormat.MEDIUM, Locale.getDefault()).format(Date(at))
}

/** Title of the confirmation that comes before removing synced photos from the phone. */
fun removeSyncedTitle(count: Int): String = "Move ${photoCount(count)} to the trash?"

/** Body lines of that confirmation; the count in the title is the number that will be requested for deletion. */
fun removeSyncedLines(count: Int, kept: Int, environmentName: String, albumName: String): List<String> = buildList {
    add("These photos in \"$albumName\" are already on the $environmentName server. They will be moved to the trash on this phone.")
    add("Android asks you to confirm once more. Trashed photos stay in Android's trash for about 30 days, so you can still restore them; the space is freed when the trash is emptied.")
    if (kept > 0) add("${photoCount(kept)} changed after the upload and stay on the phone.")
}

/** The hint under "Stop" while a run is active: the run lives in a foreground service, so the app may be left. */
fun runningHint(): String = "You can leave the app; progress shows in the notification"

/** Android 13+ needs a runtime grant for notifications; asked at most once per screen instance, never below API 33. */
fun shouldAskForNotifications(sdkInt: Int, granted: Boolean, alreadyAsked: Boolean): Boolean =
    sdkInt >= 33 && !granted && !alreadyAsked

/** "1 file" / "2 files". */
fun fileCount(n: Int): String = if (n == 1) "1 file" else "$n files"

fun photoCount(n: Int): String = if (n == 1) "1 photo" else "$n photos"

fun imageCount(n: Int): String = if (n == 1) "1 image" else "$n images"

/** X / Y as a bar fraction in 0..1; Y = 0 gives 0 (never NaN), X above Y (deleted-but-uploaded files) is capped. */
fun progressFraction(counts: TrackerCounts): Float =
    if (counts.supported <= 0) 0f else (counts.uploaded.toFloat() / counts.supported).coerceIn(0f, 1f)

/** A7: the part of X the server already had; null (no line) at 0. */
fun duplicatesText(counts: TrackerCounts): String? =
    counts.duplicates.takeIf { it > 0 }?.let { "$it already on the server (duplicates)" }

/** A7: uploads that predate the recorded answer; null (no line) once there are none. */
fun unclassifiedText(counts: TrackerCounts): String? =
    counts.unclassified.takeIf { it > 0 }?.let { "$it uploaded before this count existed" }

fun SyncState.isTerminal(): Boolean = this is SyncState.Finished || this is SyncState.Stopped || this is SyncState.Failed

/** Everything the buttons of the screen depend on, derived in one pure place. */
data class SyncControls(
    val canChooseAlbum: Boolean,
    val canSync: Boolean,
    val canStop: Boolean,
    val canRefresh: Boolean,
    val canChangeAlbum: Boolean,
    val batchSizeAppliesNextBatch: Boolean,
)

fun syncControls(hasAlbum: Boolean, counts: TrackerCounts, scan: ScanState, sync: SyncState, busy: Boolean): SyncControls {
    val running = sync.isActive
    val stopping = sync is SyncState.Stopping
    val scanning = scan == ScanState.Scanning
    val granted = scan != ScanState.PermissionLost
    return SyncControls(
        canChooseAlbum = !hasAlbum && !busy,
        canSync = hasAlbum && granted && counts.pending > 0 && !running && !busy,
        canStop = running && !stopping,
        canRefresh = hasAlbum && !scanning && !busy,
        canChangeAlbum = hasAlbum && !busy,
        batchSizeAppliesNextBatch = running,
    )
}

/**
 * One line for the scan, or null when there is nothing to say (idle). A lost grant has its own card (one message, one
 * "Choose album again"), so it says nothing here.
 */
fun scanStatusText(scan: ScanState, format: TimeFormatter = DefaultTimeFormatter): String? = when (scan) {
    ScanState.Idle -> null
    ScanState.Scanning -> "Scanning the album..."
    is ScanState.Done -> "Last refreshed at ${format(scan.at)}"
    ScanState.PermissionLost -> null
    is ScanState.Failed -> when (scan.reason) {
        ScanFailure.NO_ALBUM -> "No album is selected."
        ScanFailure.LISTING_INCOMPLETE ->
            "The album could not be listed completely (still loading or unavailable, for example a removed card). Counts are unchanged; try Refresh again."
        ScanFailure.TRACKER_ERROR -> "Could not update the list of files. Try Refresh again."
        ScanFailure.CANCELLED -> "The refresh was interrupted. Try Refresh again."
    }
}

/** True when the scan state is a problem the user should see highlighted (the text is still always shown). */
fun scanIsProblem(scan: ScanState): Boolean = scan is ScanState.Failed || scan == ScanState.PermissionLost

/** Text of the lost-access card (the only place that says it). */
const val ACCESS_LOST_TITLE = "Access to the album was lost."
const val ACCESS_LOST_HELP = "Your upload list is kept. Choose the same folder again to continue."

const val ACCESS_LOST_HELP_GALLERY = "Your upload list is kept. Allow photo access and choose the same gallery album again to continue."

/** A gallery (MediaStore) album is re-picked through the gallery chooser; the folder picker cannot select it. */
fun repickUsesGallery(album: AlbumSelection?): Boolean = album?.treeUri?.let(AlbumKey::isMediaStore) == true

fun accessLostHelp(album: AlbumSelection?): String = if (repickUsesGallery(album)) ACCESS_LOST_HELP_GALLERY else ACCESS_LOST_HELP

/** Actionable text for every [SyncError]. [engineMessage] is the engine's own text, used only to recognise "backend too old". */
fun syncErrorMessage(error: SyncError, engineMessage: String = ""): String = when (error) {
    SyncError.NETWORK -> "No answer from the server. Check the connection and the server address, then sync again. Unsent files stay pending."
    SyncError.SERVER -> when (engineMessage) {
        SyncEngine.BACKEND_TOO_OLD_MESSAGE -> "The server is too old for album sync. Update the backend, then sync again."
        SyncEngine.PROD_SERVER_MESSAGE -> "The files could not be stored. Try again later."
        else -> "The server failed while receiving files. Try again later; unsent files stay pending."
    }
    SyncError.INBOX_FULL_OR_UNWRITABLE -> "The server inbox is full or not writable - run ingestion or check the server, then sync again."
    SyncError.DISK_LOW -> "The server is almost out of disk space. Free some space on the server, then sync again."
    SyncError.RATE_LIMITED -> "The server keeps asking us to slow down. Wait a few minutes, then sync again."
    // The engine's detail (an exception text or the server's reply) is never shown; see the app log.
    SyncError.UNEXPECTED -> "Something unexpected went wrong. Unsent files stay pending; try again."
    SyncError.NO_ALBUM -> "No album is selected. Choose an album folder first."
    SyncError.PERMISSION_LOST -> "Access to the album was lost. Choose the album again."
    SyncError.FILE_READ_ERROR ->
        "A file in the album could not be read (it may be on a removed card or not downloaded yet). Nothing was rejected; sync again later."
    // The prod route (A7b plan D10): the texts of the web upload page (upload/messages.ts).
    SyncError.SIGNED_OUT -> "Please sign in again."
    SyncError.NOT_ALLOWED -> "Uploads are not available for your account."
    SyncError.DAILY_CAP -> "Daily upload limit reached. Try again tomorrow."
    SyncError.INBOX_FULL -> "The upload inbox is full. Try again later."
    SyncError.UPLOADS_UNAVAILABLE -> "Uploads are not available right now. Try again later."
}

/** Errors where the fix is to pick the album again (shows the same action as the lost-access state). */
fun syncErrorNeedsRepick(error: SyncError): Boolean = error == SyncError.PERMISSION_LOST || error == SyncError.NO_ALBUM

private fun SyncState.needsRepick(): Boolean = this is SyncState.Failed && syncErrorNeedsRepick(error)

/**
 * "Choose album again" appears exactly once: in the lost-access card while the scan reports a lost grant, otherwise
 * in the sync card after a failure that needs it. Both predicates are exclusive by construction.
 */
fun lostAccessCardVisible(scan: ScanState): Boolean = scan == ScanState.PermissionLost

fun repickInSyncCard(scan: ScanState, sync: SyncState): Boolean = !lostAccessCardVisible(scan) && sync.needsRepick()

/** While the lost-access card speaks, a sync failure that says the same thing is not repeated. */
fun syncStatusHidden(scan: ScanState, sync: SyncState): Boolean = lostAccessCardVisible(scan) && sync.needsRepick()

/** How a change of text is announced to a screen reader. */
enum class Announce { NONE, POLITE, ASSERTIVE }

/** Progress updates every batch are not announced; waiting, stopping and the end of a run are; a failure is assertive. */
fun syncAnnouncement(sync: SyncState): Announce = when (sync) {
    SyncState.Idle, is SyncState.Running -> Announce.NONE
    is SyncState.Waiting, is SyncState.Stopping, is SyncState.Finished, is SyncState.Stopped -> Announce.POLITE
    is SyncState.Failed -> Announce.ASSERTIVE
}

/** The line under the Sync button when there is nothing to send, null when the button explains itself. */
fun nothingToSendText(counts: TrackerCounts, scan: ScanState, sync: SyncState): String? = when {
    counts.pending > 0 || sync != SyncState.Idle || scan == ScanState.PermissionLost -> null
    counts.supported == 0 && scan !is ScanState.Done -> "The album has not been scanned yet. Use Refresh."
    counts.supported == 0 -> "The album has no supported images."
    else -> "Nothing to send."
}

fun summaryText(summary: SyncSummary): String {
    val parts = mutableListOf("${summary.uploaded} uploaded")
    if (summary.duplicates > 0) parts += "${summary.duplicates} already on the server"
    if (summary.rejected > 0) parts += "${summary.rejected} rejected"
    return parts.joinToString(", ")
}

/** Headline of the sync state, null for Idle. Failed uses [syncErrorMessage]. */
fun syncStatusText(sync: SyncState, format: TimeFormatter = DefaultTimeFormatter): String? = when (sync) {
    SyncState.Idle -> null
    is SyncState.Running ->
        if (sync.batchNumber <= 0) "Starting..." else "Sending batch ${sync.batchNumber} (${fileCount(sync.currentBatchSize)})... ${summaryText(sync.summary)} so far"
    is SyncState.Waiting -> when (sync.reason) {
        WaitReason.RATE_LIMITED -> "Server asked us to wait, resuming at ${format(sync.resumeAt)}"
        WaitReason.PACING -> "Pacing requests to stay under the server limit, resuming at ${format(sync.resumeAt)}"
        WaitReason.NEEDS_WIFI -> "Waiting for Wi-Fi"
        WaitReason.NO_NETWORK -> "Waiting for network"
        WaitReason.RETRY_BACKOFF -> "Retrying after an error, resuming at ${format(sync.resumeAt)}"
    }
    is SyncState.Stopping -> "Stopping..."
    is SyncState.Finished -> "Finished: ${summaryText(sync.summary)}"
    is SyncState.Stopped -> "Stopped: ${summaryText(sync.summary)}. Unsent files stay pending."
    is SyncState.Failed -> syncErrorMessage(sync.error, sync.message)
}

/** "20 MB", derived from the one place that defines the limit. */
val MaxFileSizeText: String = "${SupportedImages.MAX_FILE_SIZE_BYTES / (1024 * 1024)} MB"

/** Human text of a rejection reason code (local codes, `server_error`, or the backend's own reason text). */
fun rejectionReasonText(reason: String?): String = when {
    reason.isNullOrBlank() -> "Rejected"
    reason == SupportedImages.REASON_UNSUPPORTED_TYPE -> "Not a supported image type"
    reason == SupportedImages.REASON_TOO_LARGE -> "Larger than $MaxFileSizeText"
    reason == SyncEngine.REASON_FILE_UNAVAILABLE -> "The file is no longer available on the phone"
    reason == RejectionReasons.SERVER_ERROR -> "The server failed on this file"
    reason.startsWith("Unsupported file type") || reason.startsWith("Unsupported file extension") ->
        "Not a supported image type (server)"
    reason.startsWith("File too large") -> "Larger than the server limit"
    reason.startsWith("File content does not match") -> "The content is not a valid image"
    else -> reason // an unknown backend reason is shown as it came
}

/** One paragraph of the change-album confirmation; a warning is drawn with the error colour plus an icon. */
data class DialogLine(val text: String, val isWarning: Boolean = false)

/** The lines of the change-album confirmation. [syncRunning]: a running sync will be stopped by confirming. */
fun changeAlbumDialogLines(plan: ChangeAlbumPlan, syncRunning: Boolean): List<DialogLine> = buildList {
    val oldName = plan.currentAlbum?.displayName?.ifBlank { null } ?: "the current album"
    add(DialogLine("Change from \"$oldName\" to \"${plan.newDisplayName}\"?"))
    add(DialogLine("This resets the upload list of this environment. These entries are forgotten:"))
    add(DialogLine("${plan.uploaded} uploaded"))
    add(DialogLine("${plan.pending} pending"))
    add(DialogLine("${plan.rejected} rejected"))
    add(
        DialogLine(
            "Files already on the server stay there. The new album is scanned from scratch and files that are already " +
                "on the server are reported as duplicates.",
        ),
    )
    if (plan.looksLikeAppOwnFolder) {
        add(DialogLine("This looks like a folder this app saves memes into. Syncing it would send memes back to the server.", isWarning = true))
    }
    if (plan.needsRegrant) add(DialogLine("Access to this folder will be granted again."))
    if (syncRunning) add(DialogLine("The running sync will be stopped."))
}

/** Only `server_error` can be retried; every other rejection is permanent. */
fun canRetry(reason: String?): Boolean = reason == RejectionReasons.SERVER_ERROR

/** What the gallery permission card says; only access FULL lists albums, so every other level explains what is missing. */
fun permissionCardText(access: MediaAccess): String = when (access) {
    MediaAccess.FULL -> "Photo access is allowed."
    MediaAccess.PARTIAL -> "Allow access to all photos to sync a whole album"
    MediaAccess.DENIED -> "Allow access to your photos to choose a gallery album."
    MediaAccess.BLOCKED -> "Photo access is turned off. Open the system settings for this app and allow access to all photos."
}
