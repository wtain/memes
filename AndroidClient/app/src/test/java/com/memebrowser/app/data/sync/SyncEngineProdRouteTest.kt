package com.memebrowser.app.data.sync

import com.memebrowser.app.data.model.FailedFile
import com.memebrowser.app.data.repository.RouteResolution
import com.memebrowser.app.data.repository.UploadAttempt
import com.memebrowser.app.data.repository.UploadRoute
import com.memebrowser.app.data.tracker.AlbumSelection
import com.memebrowser.app.data.tracker.ScannedFile
import com.memebrowser.app.data.tracker.TrackedFileState.PENDING
import com.memebrowser.app.data.tracker.TrackedFileState.REJECTED
import com.memebrowser.app.data.tracker.TrackedFileState.UPLOADED
import com.memebrowser.app.data.tracker.TrackerSql
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/**
 * Album sync to a prod environment (A7b Task 5, plan D5, D7, D8): the route is chosen per run attempt from the synced
 * environment's capabilities, prod batches are at most 10 files and 47,185,920 estimated bytes, and every request-level
 * answer of the prod route maps to a fixed state; nothing on the prod route is ever isolated or rejected per file.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class SyncEngineProdRouteTest {

    @get:Rule
    val tmp = TemporaryFolder()

    private val env = "prod-env"
    private val prod = RouteResolution.Route(UploadRoute.PROD)

    private fun TestScope.harness(autoRetry: Boolean = false, batch: Int = 50) =
        SyncHarness(testScheduler, tmp.root, batch).also { it.settings.autoRetry = autoRetry }

    private fun SyncHarness.state() = engine.state(env).value

    private fun SyncHarness.failedState(): SyncState.Failed {
        val s = state()
        assertTrue("state was $s", s is SyncState.Failed)
        return s as SyncState.Failed
    }

    /** Pending files with explicit sizes and names, sent in list order. */
    private suspend fun SyncHarness.seedSized(files: List<Pair<String, Long>>) {
        settings.albums[env] = AlbumSelection(TREE, "Camera")
        val scanned = files.mapIndexed { i, (name, size) -> ScannedFile("d$i", name, "image/jpeg", size, 1_000_000L - i) }
        tracker.syncScan(env, TREE, scanned, scanId = 1L)
    }

    // ---- route choice (D5) --------------------------------------------------------------------------------

    @Test
    fun devRoute_keepsTodaysBatching() = runTest {
        val h = harness()
        h.seed(env, 25)
        h.engine.start(env)
        advanceUntilIdle()
        assertTrue(h.state() is SyncState.Finished)
        assertEquals(listOf(25), h.uploader.calls.map { it.second.size })
        assertEquals(listOf(UploadRoute.DEV), h.uploader.routes)
    }

    @Test
    fun prodContributor_usesTheContributionsRouteInBatchesOfTen() = runTest {
        val h = harness()
        h.uploader.routeAnswer = { prod }
        h.seed(env, 25)
        h.engine.start(env)
        advanceUntilIdle()
        assertTrue(h.state() is SyncState.Finished)
        assertEquals(listOf(10, 10, 5), h.uploader.calls.map { it.second.size })
        assertEquals(List(3) { UploadRoute.PROD }, h.uploader.routes)
        assertEquals(25, h.count(env, UPLOADED))
    }

    @Test
    fun prodBatchSizeBelowTenIsKept() = runTest {
        val h = harness(batch = 4)
        h.uploader.routeAnswer = { prod }
        h.seed(env, 9)
        h.engine.start(env)
        advanceUntilIdle()
        assertEquals(listOf(4, 4, 1), h.uploader.calls.map { it.second.size })
    }

    @Test
    fun prodUser_sendsNothingAndFailsNotAllowed() = runTest {
        val h = harness(autoRetry = true)
        h.uploader.routeAnswer = { RouteResolution.NotAllowed(anonymous = false) }
        h.seed(env, 3)
        h.engine.start(env)
        advanceUntilIdle()
        assertEquals(SyncError.NOT_ALLOWED, h.failedState().error)
        assertTrue(h.uploader.calls.isEmpty())
        assertEquals(1, h.uploader.routeCalls) // not auto-retried
        assertEquals(3, h.count(env, PENDING))
    }

    @Test
    fun prodAnonymous_sendsNothingAndFailsSignedOut() = runTest {
        val h = harness(autoRetry = true)
        h.uploader.routeAnswer = { RouteResolution.NotAllowed(anonymous = true) }
        h.seed(env, 3)
        h.engine.start(env)
        advanceUntilIdle()
        assertEquals(SyncError.SIGNED_OUT, h.failedState().error)
        assertTrue(h.uploader.calls.isEmpty())
        assertEquals(1, h.uploader.routeCalls)
    }

    @Test
    fun routeCheckFailing_isARetryableNetworkFailure_andTheRouteIsCheckedPerAttempt() = runTest {
        val h = harness(autoRetry = true)
        h.uploader.routeAnswer = { if (h.uploader.routeCalls == 1) RouteResolution.Unavailable("offline") else prod }
        h.seed(env, 3)
        val seen = h.recordStates(env, backgroundScope, testScheduler)
        h.engine.start(env)
        advanceUntilIdle()
        assertTrue(seen.any { it is SyncState.Waiting && it.reason == WaitReason.RETRY_BACKOFF })
        assertTrue(h.state() is SyncState.Finished)
        assertEquals(2, h.uploader.routeCalls)
        assertEquals(listOf(UploadRoute.PROD), h.uploader.routes)
    }

    @Test
    fun routeCheckFailing_withoutAutoRetry_isNetwork() = runTest {
        val h = harness()
        h.uploader.routeAnswer = { RouteResolution.Unavailable("offline") }
        h.seed(env, 1)
        h.engine.start(env)
        advanceUntilIdle()
        assertEquals(SyncError.NETWORK, h.failedState().error)
        assertTrue(h.uploader.calls.isEmpty())
    }

    @Test
    fun unexpectedRouteAnswer_isUnexpectedAndNotRetried() = runTest {
        val h = harness(autoRetry = true)
        h.uploader.routeAnswer = { RouteResolution.Unexpected("unknown stage") }
        h.seed(env, 1)
        h.engine.start(env)
        advanceUntilIdle()
        assertEquals(SyncError.UNEXPECTED, h.failedState().error)
        assertEquals(1, h.uploader.routeCalls)
    }

    @Test
    fun nothingPending_checksNoRoute() = runTest {
        val h = harness()
        h.uploader.routeAnswer = { prod }
        h.seed(env, 0)
        h.settings.albums[env] = AlbumSelection(TREE, "Camera")
        h.engine.start(env)
        advanceUntilIdle()
        assertTrue(h.state() is SyncState.Finished)
        assertEquals(0, h.uploader.routeCalls)
    }

    // ---- prod batching by bytes (D7) ----------------------------------------------------------------------

    @Test
    fun prodBatchStopsBeforeTheByteBound() = runTest {
        val h = harness()
        h.uploader.routeAnswer = { prod }
        // Each file costs 5,000,000 + 512 + 4 x 6 = 5,000,536; 1,024 + 9 x that = 45,005,848 fits, ten would be 50,006,384.
        h.seedSized((0 until 10).map { "p$it.jpg" to 5_000_000L })
        h.engine.start(env)
        advanceUntilIdle()
        assertEquals(listOf(9, 1), h.uploader.calls.map { it.second.size })
    }

    @Test
    fun prodBatchExactlyAtTheBoundIsKept_oneByteMoreIsSplit() = runTest {
        // 1,024 + 4 x (11,795,692 + 512 + 4 x 5) = 47,185,920 exactly.
        val exact = 11_795_692L
        val h = harness()
        h.uploader.routeAnswer = { prod }
        h.seedSized((0 until 4).map { "a$it.jp" to exact }) // names of 5 characters
        h.engine.start(env)
        advanceUntilIdle()
        assertEquals(listOf(4), h.uploader.calls.map { it.second.size })
        assertEquals(47_185_920L, prodBatchEstimate(h.rows(env)))

        val tmp2 = TemporaryFolder().also { it.create() }
        val h2 = SyncHarness(testScheduler, tmp2.root, 50)
        h2.uploader.routeAnswer = { prod }
        h2.seedSized(listOf("a0.jp" to exact + 1) + (1 until 4).map { "a$it.jp" to exact })
        h2.engine.start(env)
        advanceUntilIdle()
        assertEquals(listOf(3, 1), h2.uploader.calls.map { it.second.size })
        tmp2.delete()
    }

    @Test
    fun devRouteHasNoByteBound() = runTest {
        val h = harness()
        h.seedSized((0 until 12).map { "p$it.jpg" to 5_000_000L })
        h.engine.start(env)
        advanceUntilIdle()
        assertEquals(listOf(12), h.uploader.calls.map { it.second.size })
    }

    @Test
    fun a413ResendsTheBatchOneFileAtATimeWithoutRejecting() = runTest {
        for (detail in listOf("too_large", null)) {
            val t = TemporaryFolder().also { it.create() }
            val h = SyncHarness(testScheduler, t.root, 50)
            h.uploader.routeAnswer = { prod }
            h.uploader.handler = { _, files ->
                if (files.size > 1) UploadAttempt.HttpError(413, detail, null) else FakeUploader.acceptAll(files)
            }
            h.seed(env, 3)
            h.engine.start(env)
            advanceUntilIdle()
            assertTrue("$detail: ${h.state()}", h.state() is SyncState.Finished)
            assertEquals(listOf(3, 1, 1, 1), h.uploader.calls.map { it.second.size })
            assertEquals(listOf("f0", "f1", "f2"), h.uploader.calls.drop(1).map { it.second.single() })
            assertEquals(3, h.count(env, UPLOADED))
            assertEquals(0, h.count(env, REJECTED))
            t.delete()
        }
    }

    @Test
    fun aLoneFileStill413_failsUnexpectedAndStaysPending() = runTest {
        val h = harness(autoRetry = true)
        h.uploader.routeAnswer = { prod }
        h.uploader.handler = { _, files ->
            if (files.size > 1 || files.single().documentId == "f1") UploadAttempt.HttpError(413, "too_large", null)
            else FakeUploader.acceptAll(files)
        }
        h.seed(env, 3)
        h.engine.start(env)
        advanceUntilIdle()
        // The batch of 3 got 413: f0 alone is accepted, f1 alone 413 ends the run; f2 was never sent alone.
        val f = h.failedState()
        assertEquals(SyncError.UNEXPECTED, f.error)
        assertEquals(PENDING, h.row(env, "f1").state)
        assertEquals(PENDING, h.row(env, "f2").state)
        assertEquals(UPLOADED, h.row(env, "f0").state)
        assertEquals(0, h.count(env, REJECTED))
        assertEquals(1, h.uploader.routeCalls) // not auto-retried
    }

    @Test
    fun aSingleFileBatch413_failsUnexpectedAtOnce() = runTest {
        val h = harness()
        h.uploader.routeAnswer = { prod }
        h.uploader.handler = { _, _ -> UploadAttempt.HttpError(413, null, null) }
        h.seed(env, 1)
        h.engine.start(env)
        advanceUntilIdle()
        assertEquals(SyncError.UNEXPECTED, h.failedState().error)
        assertEquals(1, h.uploader.calls.size)
        assertEquals(PENDING, h.row(env, "f0").state)
    }

    // ---- the answer table of the prod route (D8) ----------------------------------------------------------

    private data class Row(val code: Int, val detail: String?, val error: SyncError, val retried: Boolean)

    private val table = listOf(
        Row(401, "Not authenticated", SyncError.SIGNED_OUT, false),
        Row(404, "Not Found", SyncError.NOT_ALLOWED, false),
        Row(404, null, SyncError.NOT_ALLOWED, false),
        Row(409, "contributions_are_made_on_prod", SyncError.UNEXPECTED, false),
        Row(422, "too_many_files", SyncError.UNEXPECTED, false),
        Row(422, null, SyncError.UNEXPECTED, false),
        Row(429, "daily_cap", SyncError.DAILY_CAP, false),
        Row(503, "inbox_unavailable", SyncError.UPLOADS_UNAVAILABLE, false),
        Row(503, "duplicate_check_unavailable", SyncError.UPLOADS_UNAVAILABLE, true),
        Row(503, null, SyncError.SERVER, true),
        Row(507, "inbox_full", SyncError.INBOX_FULL, false),
        Row(507, null, SyncError.INBOX_FULL, false),
        Row(500, "inbox_write_failed", SyncError.SERVER, true),
        Row(500, null, SyncError.SERVER, true),
        Row(502, null, SyncError.SERVER, true),
        Row(400, null, SyncError.UNEXPECTED, false),
        // The upload client follows no redirect: a 3xx is a request-level answer like any other status.
        Row(302, null, SyncError.UNEXPECTED, false),
        Row(307, null, SyncError.UNEXPECTED, false),
    )

    @Test
    fun everyRowOfTheAnswerTable_neverIsolatesOrRejects() = runTest {
        for (row in table) {
            val t = TemporaryFolder().also { it.create() }
            val h = SyncHarness(testScheduler, t.root, 50).also { it.settings.autoRetry = true }
            h.uploader.routeAnswer = { prod }
            h.uploader.handler = { _, _ -> UploadAttempt.HttpError(row.code, row.detail, null) }
            h.seed(env, 3)
            val seen = h.recordStates(env, backgroundScope, testScheduler)
            h.engine.start(env)
            advanceUntilIdle()
            val f = h.failedState()
            assertEquals("$row", row.error, f.error)
            val backedOff = seen.any { it is SyncState.Waiting && it.reason == WaitReason.RETRY_BACKOFF }
            assertEquals("$row retried", row.retried, backedOff)
            if (!row.retried) assertEquals("$row", 1, h.uploader.calls.size)
            // Never isolate (no request of a single file out of the 3) and never reject a file.
            assertTrue("$row", h.uploader.calls.all { it.second.size == 3 })
            assertEquals("$row", 0, h.count(env, REJECTED))
            assertEquals("$row", 3, h.count(env, PENDING))
            assertTrue("$row", h.uploader.routes.all { it == UploadRoute.PROD })
            if (row.error == SyncError.SERVER) assertEquals(SyncEngine.PROD_SERVER_MESSAGE, f.message)
            t.delete()
        }
    }

    @Test
    fun theDevRouteStillIsolatesA500() = runTest {
        val h = harness()
        h.uploader.handler = { _, files ->
            if (files.size > 1) UploadAttempt.HttpError(500, null, null) else FakeUploader.acceptAll(files)
        }
        h.seed(env, 2)
        h.engine.start(env)
        advanceUntilIdle()
        assertEquals(listOf(2, 1, 1), h.uploader.calls.map { it.second.size })
    }

    @Test
    fun theDevRouteKeepsItsOwn503And507() = runTest {
        for ((code, error) in listOf(503 to SyncError.INBOX_FULL_OR_UNWRITABLE, 507 to SyncError.DISK_LOW, 404 to SyncError.UNEXPECTED)) {
            val t = TemporaryFolder().also { it.create() }
            val h = SyncHarness(testScheduler, t.root, 50)
            h.uploader.handler = { _, _ -> UploadAttempt.HttpError(code, "x", null) }
            h.seed(env, 1)
            h.engine.start(env)
            advanceUntilIdle()
            assertEquals(error, h.failedState().error)
            t.delete()
        }
    }

    @Test
    fun aRateLimit429WaitsAndRetriesTheSameBatch_butDailyCapDoesNot() = runTest {
        val h = harness()
        h.uploader.routeAnswer = { prod }
        h.uploader.handler = { _, files ->
            if (h.uploader.calls.size == 1) UploadAttempt.HttpError(429, "Too many requests", 5L) else FakeUploader.acceptAll(files)
        }
        h.seed(env, 3)
        val seen = h.recordStates(env, backgroundScope, testScheduler)
        h.engine.start(env)
        advanceUntilIdle()
        assertTrue(seen.any { it is SyncState.Waiting && it.reason == WaitReason.RATE_LIMITED })
        assertTrue(h.state() is SyncState.Finished)
        assertEquals(listOf(3, 3), h.uploader.calls.map { it.second.size })

        val t = TemporaryFolder().also { it.create() }
        val h2 = SyncHarness(testScheduler, t.root, 50)
        h2.uploader.routeAnswer = { prod }
        h2.uploader.handler = { _, _ -> UploadAttempt.HttpError(429, "daily_cap", 60L) }
        h2.seed(env, 3)
        val seen2 = h2.recordStates(env, backgroundScope, testScheduler)
        h2.engine.start(env)
        advanceUntilIdle()
        assertFalse(seen2.any { it is SyncState.Waiting })
        assertEquals(SyncError.DAILY_CAP, h2.failedState().error)
        assertEquals(1, h2.uploader.calls.size)
        t.delete()
    }

    @Test
    fun theOneByOnePassMapsItsAnswersWithTheSameTable() = runTest {
        val h = harness()
        h.uploader.routeAnswer = { prod }
        h.uploader.handler = { _, files ->
            when {
                files.size > 1 -> UploadAttempt.HttpError(413, null, null)
                files.single().documentId == "f1" -> UploadAttempt.HttpError(429, "daily_cap", null)
                else -> FakeUploader.acceptAll(files)
            }
        }
        h.seed(env, 3)
        h.engine.start(env)
        advanceUntilIdle()
        assertEquals(SyncError.DAILY_CAP, h.failedState().error)
        assertEquals(UPLOADED, h.row(env, "f0").state)
        assertEquals(PENDING, h.row(env, "f1").state)
        assertEquals(0, h.count(env, REJECTED))
    }

    // ---- the per-file index contract is unchanged on the prod route ---------------------------------------

    @Test
    fun prodResponsesAreMappedByIndex() = runTest {
        val h = harness()
        h.uploader.routeAnswer = { prod }
        h.uploader.handler = { _, files ->
            if (h.uploader.calls.size == 1) {
                response(
                    listOf(accepted(2, files[2].displayName), accepted(1, files[1].displayName, "duplicate")),
                    listOf(FailedFile(files[0].displayName, "invalid image", 0)),
                )
            } else FakeUploader.acceptAll(files)
        }
        h.seed(env, 4)
        h.engine.start(env)
        advanceUntilIdle()
        assertEquals(REJECTED, h.row(env, "f0").state)
        assertEquals("invalid image", h.row(env, "f0").rejectionReason)
        assertEquals(TrackerSql.ANSWER_DUPLICATE, h.row(env, "f1").uploadAnswer)
        assertEquals(TrackerSql.ANSWER_ACCEPTED, h.row(env, "f2").uploadAnswer)
        assertEquals(UPLOADED, h.row(env, "f3").state)
        assertEquals(SyncSummary(uploaded = 2, duplicates = 1, rejected = 1), (h.state() as SyncState.Finished).summary)
    }
}
