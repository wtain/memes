package com.memebrowser.app.ui.sync

import com.memebrowser.app.data.album.ChangeAlbumPlan
import com.memebrowser.app.data.album.MediaAccess
import com.memebrowser.app.data.album.ScanFailure
import com.memebrowser.app.data.album.ScanState
import com.memebrowser.app.data.sync.SyncEngine
import com.memebrowser.app.data.sync.SyncError
import com.memebrowser.app.data.sync.SyncState
import com.memebrowser.app.data.sync.SyncSummary
import com.memebrowser.app.data.sync.WaitReason
import com.memebrowser.app.data.tracker.AlbumSelection
import com.memebrowser.app.data.tracker.RejectionReasons
import com.memebrowser.app.data.tracker.SupportedImages
import com.memebrowser.app.data.tracker.TrackerCounts
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SyncMappersTest {

    private val fmt: TimeFormatter = { "T$it" }
    private val counts = TrackerCounts(uploaded = 4, supported = 10, rejected = 1, pending = 5)
    private val running = SyncState.Running(1, 1, 5, SyncSummary())

    // ---- progress ------------------------------------------------------------------------------------------------

    @Test
    fun `duplicates and unclassified lines show only when non zero`() {
        assertNull(duplicatesText(TrackerCounts(10, 10, 0, 0, duplicates = 0)))
        assertEquals("215 already on the server (duplicates)", duplicatesText(TrackerCounts(300, 300, 0, 0, duplicates = 215)))
        assertNull(unclassifiedText(TrackerCounts(10, 10, 0, 0, unclassified = 0)))
        assertEquals("12551 uploaded before this count existed", unclassifiedText(TrackerCounts(12551, 12552, 0, 1, unclassified = 12551)))
    }

    @Test
    fun `progress fraction is x over y, zero for an empty album and capped at one`() {
        assertEquals(0.4f, progressFraction(counts), 0.0001f)
        assertEquals(0f, progressFraction(TrackerCounts.EMPTY), 0f)
        assertEquals(1f, progressFraction(TrackerCounts(uploaded = 7, supported = 5, rejected = 0, pending = 0)), 0f)
    }

    // ---- enablement ---------------------------------------------------------------------------------------------

    @Test
    fun `sync now needs an album, pending files, a granted album and no run`() {
        assertTrue(syncControls(true, counts, ScanState.Idle, SyncState.Idle, busy = false).canSync)
        assertFalse(syncControls(false, counts, ScanState.Idle, SyncState.Idle, false).canSync)
        assertFalse(syncControls(true, counts.copy(pending = 0), ScanState.Idle, SyncState.Idle, false).canSync)
        assertFalse(syncControls(true, counts, ScanState.PermissionLost, SyncState.Idle, false).canSync)
        assertFalse(syncControls(true, counts, ScanState.Idle, running, false).canSync)
        assertFalse(syncControls(true, counts, ScanState.Idle, SyncState.Idle, busy = true).canSync)
        // A failed or finished earlier run does not block the next one.
        assertTrue(syncControls(true, counts, ScanState.Done(1), SyncState.Finished(SyncSummary(), 1), false).canSync)
    }

    @Test
    fun `stop is offered while running or waiting but not once stopping`() {
        assertTrue(syncControls(true, counts, ScanState.Idle, running, false).canStop)
        val waiting = SyncState.Waiting(WaitReason.PACING, 1, 0, SyncSummary())
        assertTrue(syncControls(true, counts, ScanState.Idle, waiting, false).canStop)
        assertFalse(syncControls(true, counts, ScanState.Idle, SyncState.Stopping(SyncSummary()), false).canStop)
        assertFalse(syncControls(true, counts, ScanState.Idle, SyncState.Idle, false).canStop)
    }

    @Test
    fun `refresh needs an album and no running scan, choose album only without one`() {
        assertTrue(syncControls(true, counts, ScanState.Idle, SyncState.Idle, false).canRefresh)
        assertFalse(syncControls(true, counts, ScanState.Scanning, SyncState.Idle, false).canRefresh)
        assertFalse(syncControls(false, counts, ScanState.Idle, SyncState.Idle, false).canRefresh)
        assertTrue(syncControls(false, counts, ScanState.Idle, SyncState.Idle, false).canChooseAlbum)
        assertFalse(syncControls(true, counts, ScanState.Idle, SyncState.Idle, false).canChooseAlbum)
        assertTrue(syncControls(true, counts, ScanState.Idle, SyncState.Idle, false).canChangeAlbum)
        assertTrue(syncControls(true, counts, ScanState.Idle, running, false).batchSizeAppliesNextBatch)
        assertFalse(syncControls(true, counts, ScanState.Idle, SyncState.Idle, false).batchSizeAppliesNextBatch)
    }

    // ---- scan text -----------------------------------------------------------------------------------------------

    @Test
    fun `scan text covers every state`() {
        assertNull(scanStatusText(ScanState.Idle, fmt))
        assertEquals("Scanning the album...", scanStatusText(ScanState.Scanning, fmt))
        assertEquals("Last refreshed at T42", scanStatusText(ScanState.Done(42), fmt))
        assertNull(scanStatusText(ScanState.PermissionLost, fmt)) // the lost-access card owns that message
        ScanFailure.values().forEach { assertNotNull(scanStatusText(ScanState.Failed(it), fmt)) }
        assertTrue(scanStatusText(ScanState.Failed(ScanFailure.LISTING_INCOMPLETE), fmt)!!.contains("unavailable"))
        assertTrue(scanIsProblem(ScanState.Failed(ScanFailure.TRACKER_ERROR)))
        assertTrue(scanIsProblem(ScanState.PermissionLost))
        assertFalse(scanIsProblem(ScanState.Done(1)))
    }

    // ---- sync text -----------------------------------------------------------------------------------------------

    @Test
    fun `waiting texts name the reason and the resume time`() {
        val rate = SyncState.Waiting(WaitReason.RATE_LIMITED, 99, 1, SyncSummary())
        assertEquals("Server asked us to wait, resuming at T99", syncStatusText(rate, fmt))
        val pace = SyncState.Waiting(WaitReason.PACING, 7, 0, SyncSummary())
        assertTrue(syncStatusText(pace, fmt)!!.startsWith("Pacing requests to stay under the server limit"))
    }

    @Test
    fun `network and retry waiting texts`() {
        assertEquals("Waiting for Wi-Fi", syncStatusText(SyncState.Waiting(WaitReason.NEEDS_WIFI, 0, 0, SyncSummary()), fmt))
        assertEquals("Waiting for network", syncStatusText(SyncState.Waiting(WaitReason.NO_NETWORK, 0, 0, SyncSummary()), fmt))
        assertEquals(
            "Retrying after an error, resuming at T42",
            syncStatusText(SyncState.Waiting(WaitReason.RETRY_BACKOFF, 42, 1, SyncSummary()), fmt),
        )
    }

    @Test
    fun `running finished and stopped texts carry the summary`() {
        assertEquals("Starting...", syncStatusText(SyncState.Running(1, 0, 0, SyncSummary()), fmt))
        assertTrue(syncStatusText(SyncState.Running(1, 2, 50, SyncSummary(uploaded = 50)), fmt)!!.contains("batch 2 (50 files)"))
        assertEquals("Stopping...", syncStatusText(SyncState.Stopping(SyncSummary()), fmt))
        assertEquals(
            "Finished: 3 uploaded, 2 already on the server, 1 rejected",
            syncStatusText(SyncState.Finished(SyncSummary(3, 2, 1), 1), fmt),
        )
        assertTrue(syncStatusText(SyncState.Stopped(SyncSummary(uploaded = 1), 1), fmt)!!.contains("Unsent files stay pending"))
        assertNull(syncStatusText(SyncState.Idle, fmt))
    }

    @Test
    fun `every sync error has a distinct actionable message`() {
        val messages = SyncError.values().map { syncErrorMessage(it) }
        assertEquals(SyncError.values().size, messages.toSet().size)
        messages.forEach { assertTrue(it.isNotBlank()) }
        assertTrue(syncErrorMessage(SyncError.INBOX_FULL_OR_UNWRITABLE).contains("run ingestion or check the server"))
        assertTrue(syncErrorMessage(SyncError.SERVER, SyncEngine.BACKEND_TOO_OLD_MESSAGE).contains("too old"))
        assertFalse(syncErrorMessage(SyncError.SERVER, "HTTP 500").contains("too old"))
        assertFalse(syncErrorMessage(SyncError.UNEXPECTED, "HTTP 400: bad body").contains("bad body")) // no raw detail
        assertTrue(syncErrorMessage(SyncError.UNEXPECTED, "bad body").contains("try again"))
        // A reworded engine message must not silently change the text: the exact constant is what counts.
        assertFalse(syncErrorMessage(SyncError.SERVER, "backend too old").contains("too old"))
        val failed = SyncState.Failed(SyncError.DISK_LOW, "x", SyncSummary(), 1)
        assertEquals(syncErrorMessage(SyncError.DISK_LOW), syncStatusText(failed, fmt))
    }

    @Test
    fun `prod route errors use the texts of the web upload page`() {
        assertEquals("Please sign in again.", syncErrorMessage(SyncError.SIGNED_OUT))
        assertEquals("Uploads are not available for your account.", syncErrorMessage(SyncError.NOT_ALLOWED))
        assertEquals("Daily upload limit reached. Try again tomorrow.", syncErrorMessage(SyncError.DAILY_CAP))
        assertEquals("The upload inbox is full. Try again later.", syncErrorMessage(SyncError.INBOX_FULL))
        assertEquals("Uploads are not available right now. Try again later.", syncErrorMessage(SyncError.UPLOADS_UNAVAILABLE))
        assertEquals("The files could not be stored. Try again later.", syncErrorMessage(SyncError.SERVER, SyncEngine.PROD_SERVER_MESSAGE))
        // The dev route keeps its owner-facing texts.
        assertTrue(syncErrorMessage(SyncError.SERVER, "HTTP 500").contains("unsent files stay pending"))
        assertTrue(syncErrorMessage(SyncError.DISK_LOW).contains("Free some space on the server"))
        assertFalse(syncErrorNeedsRepick(SyncError.SIGNED_OUT))
    }

    @Test
    fun `only a lost album asks to pick again`() {
        assertTrue(syncErrorNeedsRepick(SyncError.PERMISSION_LOST))
        assertTrue(syncErrorNeedsRepick(SyncError.NO_ALBUM))
        assertFalse(syncErrorNeedsRepick(SyncError.NETWORK))
    }

    @Test
    fun `terminal states are exactly finished stopped and failed`() {
        assertTrue(SyncState.Finished(SyncSummary(), 1).isTerminal())
        assertTrue(SyncState.Stopped(SyncSummary(), 1).isTerminal())
        assertTrue(SyncState.Failed(SyncError.NETWORK, "", SyncSummary(), 1).isTerminal())
        assertFalse(running.isTerminal())
        assertFalse(SyncState.Idle.isTerminal())
    }

    // ---- rejection reasons ----------------------------------------------------------------------------------------

    @Test
    fun `reason codes map to text and unknown reasons stay raw`() {
        assertEquals("Not a supported image type", rejectionReasonText(SupportedImages.REASON_UNSUPPORTED_TYPE))
        assertEquals("Larger than 20 MB", rejectionReasonText(SupportedImages.REASON_TOO_LARGE))
        assertEquals("The file is no longer available on the phone", rejectionReasonText(SyncEngine.REASON_FILE_UNAVAILABLE))
        assertEquals("The server failed on this file", rejectionReasonText(RejectionReasons.SERVER_ERROR))
        assertEquals("Not a supported image type (server)", rejectionReasonText("Unsupported file type: image/heic"))
        assertEquals("Not a supported image type (server)", rejectionReasonText("Unsupported file extension: .heic"))
        assertEquals("Larger than the server limit", rejectionReasonText("File too large: more than 1 bytes (max 1)"))
        assertEquals("The content is not a valid image", rejectionReasonText("File content does not match a supported image format"))
        assertEquals("Image is 1x1 pixels", rejectionReasonText("Image is 1x1 pixels"))
        assertEquals("Rejected", rejectionReasonText(null))
        assertEquals("Rejected", rejectionReasonText(" "))
    }

    @Test
    fun `only server errors can be retried`() {
        assertTrue(canRetry(RejectionReasons.SERVER_ERROR))
        listOf(null, SupportedImages.REASON_UNSUPPORTED_TYPE, SupportedImages.REASON_TOO_LARGE, SyncEngine.REASON_FILE_UNAVAILABLE, "File too large")
            .forEach { assertFalse(canRetry(it)) }
    }

    // ---- change dialog -------------------------------------------------------------------------------------------

    private fun plan(own: Boolean = false, regrant: Boolean = false) = ChangeAlbumPlan(
        "env", "content://new", "Memes", AlbumSelection("content://old", "Camera"),
        uploaded = 5, pending = 3, rejected = 1, looksLikeAppOwnFolder = own, isSameAlbum = false, needsRegrant = regrant,
    )

    @Test
    fun `dialog states the counts, both names and the optional notes`() {
        val plain = changeAlbumDialogLines(plan(), syncRunning = false).map { it.text }
        assertTrue(plain[0].contains("Camera") && plain[0].contains("Memes"))
        assertTrue("5 uploaded" in plain && "3 pending" in plain && "1 rejected" in plain) // one line per count
        assertFalse(changeAlbumDialogLines(plan(), false).any { it.isWarning })

        val all = changeAlbumDialogLines(plan(own = true, regrant = true), syncRunning = true)
        assertTrue(all.any { it.isWarning && it.text.contains("saves memes into") })
        assertTrue(all.any { it.text.contains("granted again") })
        assertTrue(all.any { it.text.contains("running sync will be stopped") })
    }

    @Test
    fun `choose album again is offered exactly once for every scan and sync combination`() {
        val scans = listOf(ScanState.Idle, ScanState.Scanning, ScanState.Done(1), ScanState.PermissionLost, ScanState.Failed(ScanFailure.NO_ALBUM))
        val syncs = listOf(SyncState.Idle, running, SyncState.Finished(SyncSummary(), 1)) +
            SyncError.values().map { SyncState.Failed(it, "", SyncSummary(), 1) }
        for (scan in scans) for (sync in syncs) {
            val needed = scan == ScanState.PermissionLost || (sync is SyncState.Failed && syncErrorNeedsRepick(sync.error))
            val buttons = (if (lostAccessCardVisible(scan)) 1 else 0) + (if (repickInSyncCard(scan, sync)) 1 else 0)
            assertEquals("$scan / $sync", if (needed) 1 else 0, buttons)
        }
        // With a lost grant the repeated sync failure text is hidden too (one message).
        assertTrue(syncStatusHidden(ScanState.PermissionLost, SyncState.Failed(SyncError.PERMISSION_LOST, "", SyncSummary(), 1)))
        assertFalse(syncStatusHidden(ScanState.Idle, SyncState.Failed(SyncError.PERMISSION_LOST, "", SyncSummary(), 1)))
        assertFalse(syncStatusHidden(ScanState.PermissionLost, SyncState.Failed(SyncError.NETWORK, "", SyncSummary(), 1)))
    }

    @Test
    fun `image count is pluralised`() {
        assertEquals("0 images", imageCount(0))
        assertEquals("1 image", imageCount(1))
        assertEquals("2 images", imageCount(2))
    }

    @Test
    fun `a gallery album is re-picked through the gallery, a folder through the picker`() {
        val gallery = AlbumSelection("mediastore-bucket:42/Camera", "Camera")
        val folder = AlbumSelection("content://x/tree/primary%3ADCIM%2FCamera", "Camera")
        assertTrue(repickUsesGallery(gallery))
        assertFalse(repickUsesGallery(folder))
        assertFalse(repickUsesGallery(null))
        assertEquals(ACCESS_LOST_HELP_GALLERY, accessLostHelp(gallery))
        assertEquals(ACCESS_LOST_HELP, accessLostHelp(folder))
        assertEquals(ACCESS_LOST_HELP, accessLostHelp(null))
    }

    @Test
    fun `plural counts, announcements and the empty-album note`() {
        assertEquals("1 file", fileCount(1))
        assertEquals("2 files", fileCount(2))
        assertTrue(syncStatusText(SyncState.Running(1, 1, 1, SyncSummary()), fmt)!!.contains("(1 file)"))
        assertEquals(Announce.NONE, syncAnnouncement(running))
        assertEquals(Announce.POLITE, syncAnnouncement(SyncState.Finished(SyncSummary(), 1)))
        assertEquals(Announce.ASSERTIVE, syncAnnouncement(SyncState.Failed(SyncError.NETWORK, "", SyncSummary(), 1)))
        val empty = TrackerCounts.EMPTY
        assertTrue(nothingToSendText(empty, ScanState.Idle, SyncState.Idle)!!.contains("not been scanned"))
        assertEquals("The album has no supported images.", nothingToSendText(empty, ScanState.Done(1), SyncState.Idle))
        assertEquals("Nothing to send.", nothingToSendText(TrackerCounts(2, 2, 0, 0), ScanState.Done(1), SyncState.Idle))
        assertNull(nothingToSendText(counts, ScanState.Done(1), SyncState.Idle))
        assertEquals("20 MB", MaxFileSizeText)
    }

    @Test
    fun `permission card text per access level`() {
        assertEquals("Allow access to all photos to sync a whole album", permissionCardText(MediaAccess.PARTIAL))
        assertTrue(permissionCardText(MediaAccess.BLOCKED).contains("system settings", ignoreCase = true))
        assertTrue(permissionCardText(MediaAccess.DENIED).isNotBlank())
        assertTrue(permissionCardText(MediaAccess.FULL).isNotBlank())
    }

    @Test
    fun `the removal confirmation names the count, the server and the album`() {
        assertEquals("Move 1 photo to the trash?", removeSyncedTitle(1))
        assertEquals("Move 12 photos to the trash?", removeSyncedTitle(12))
        val lines = removeSyncedLines(12, kept = 2, environmentName = "General", albumName = "3 - memes")
        assertTrue(lines[0].contains("General") && lines[0].contains("3 - memes"))
        assertTrue(lines.any { it.contains("2 photos changed after the upload") })
        assertEquals(2, removeSyncedLines(12, kept = 0, environmentName = "General", albumName = "x").size)
    }

    @Test
    fun `running hint says the app may be left`() {
        assertEquals("You can leave the app; progress shows in the notification", runningHint())
    }

    @Test
    fun `notification permission is asked only on api 33 plus when not granted and not asked yet`() {
        assertTrue(shouldAskForNotifications(33, granted = false, alreadyAsked = false))
        assertTrue(shouldAskForNotifications(35, granted = false, alreadyAsked = false))
        assertFalse(shouldAskForNotifications(32, granted = false, alreadyAsked = false))
        assertFalse(shouldAskForNotifications(34, granted = true, alreadyAsked = false))
        assertFalse(shouldAskForNotifications(34, granted = false, alreadyAsked = true))
    }
}
