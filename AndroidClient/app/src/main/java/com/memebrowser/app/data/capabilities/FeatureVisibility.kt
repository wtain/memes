package com.memebrowser.app.data.capabilities

import com.memebrowser.app.data.model.CapabilitiesResponse

/**
 * What the app shows for the selected backend, derived from `GET /api/diagnostics/capabilities`.
 *
 * Pure: no I/O, no Android. A null [capabilities] (not loaded yet, failed, or an old backend that
 * answers 404) shows every dev entry, which is today's dev behaviour. On `stage == "prod"` the curator
 * and dev-only entries are hidden, and on any stage a feature flag that is false hides its entry.
 *
 * The role-gated entries (A7b D2) fail closed: they show only on prod and only when the per-caller flag
 * is exactly true, so a missing flag or a missing answer hides them.
 */
class FeatureVisibility(private val capabilities: CapabilitiesResponse?) {

    private val prod: Boolean = capabilities?.stage == "prod"
    private val features = capabilities?.features

    private fun shown(flag: Boolean?): Boolean = !prod && flag != false

    val showFlagged: Boolean get() = shown(features?.admin)
    val showFlagToggle: Boolean get() = shown(features?.admin)
    val showDescriptionFeedback: Boolean get() = shown(features?.admin)
    val showHistory: Boolean get() = shown(features?.history)
    val showTrends: Boolean get() = shown(features?.trends)
    val showStatistics: Boolean get() = shown(features?.statistics)
    val showComics: Boolean get() = shown(features?.comics)

    /** Prod: the caller may upload (contributor or admin). Dev: unless the backend says no. */
    val showAlbumSync: Boolean get() = if (prod) features?.uploads == true else features?.uploads != false

    /** The manual upload screen posts to the dev-only `/api/uploads`: never on prod (D11). */
    val showUploadFiles: Boolean get() = !prod && features?.uploads != false

    /** Suggest a note / a flag. Prod only: on dev every contribution POST is refused (409), although dev says true. */
    val contribute: Boolean get() = prod && features?.contribute == true

    val showMySuggestions: Boolean get() = contribute

    companion object {
        /** Every dev entry visible and no contributor entry: the behaviour before capabilities existed. */
        val ALL = FeatureVisibility(null)
    }
}
