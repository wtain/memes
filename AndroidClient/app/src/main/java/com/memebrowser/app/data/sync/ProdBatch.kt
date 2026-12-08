package com.memebrowser.app.data.sync

import com.memebrowser.app.data.tracker.TrackedFileEntity

/**
 * Batching of the prod route (A7b plan D7, the web's `upload/batches.ts` rule): prod takes at most [PROD_MAX_FILES]
 * files and a body of at most 45 MiB per request ([PROD_MAX_BODY_BYTES], the edge's limit too). The body is estimated
 * as [REQUEST_OVERHEAD_BYTES] per request plus, per file, its size, [PART_OVERHEAD_BYTES] and 4 bytes per character of
 * its name (UTF-8 worst case of the multipart header).
 */
internal const val PROD_MAX_FILES = 10
internal const val PROD_MAX_BODY_BYTES = 47_185_920L
internal const val REQUEST_OVERHEAD_BYTES = 1_024L
internal const val PART_OVERHEAD_BYTES = 512L

internal fun partEstimate(file: TrackedFileEntity): Long =
    file.sizeBytes + PART_OVERHEAD_BYTES + 4L * file.displayName.length

/** The estimated request body of [files] sent as one request. */
internal fun prodBatchEstimate(files: List<TrackedFileEntity>): Long =
    REQUEST_OVERHEAD_BYTES + files.sumOf(::partEstimate)

/**
 * The longest prefix of [pending] (already at most [PROD_MAX_FILES]) whose estimate stays within [PROD_MAX_BODY_BYTES].
 * Never empty when [pending] is not: a first file over the bound alone goes out alone (a 413 then fails the run, D7).
 */
internal fun prodBatch(pending: List<TrackedFileEntity>): List<TrackedFileEntity> {
    var total = REQUEST_OVERHEAD_BYTES
    val out = ArrayList<TrackedFileEntity>()
    for (file in pending.take(PROD_MAX_FILES)) {
        val cost = partEstimate(file)
        if (out.isNotEmpty() && total + cost > PROD_MAX_BODY_BYTES) break
        total += cost
        out += file
    }
    return out
}
