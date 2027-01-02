package com.memebrowser.app.data.store

import androidx.datastore.core.DataMigration
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import com.memebrowser.app.data.model.BackendEnvironment
import com.memebrowser.app.data.model.DEBUG_ENVIRONMENTS
import com.memebrowser.app.data.model.RELEASE_ENVIRONMENTS
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

private val PROD_DEFAULTS_APPLIED = booleanPreferencesKey("prod_defaults_applied")

/** 2027-01-03T00:00:00Z: an app installed from then on never had the dev servers as its built-ins. */
internal const val PROD_DEFAULTS_CUTOFF = 1_798_934_400_000L

/**
 * Whether the package's install times (epoch milliseconds) show an update of an install made before the production
 * defaults. "Clear storage" keeps both times, so "updated" alone would send a later install to the dev servers.
 */
internal fun isUpgradeFromDevDefaults(firstInstallTime: Long, lastUpdateTime: Long): Boolean =
    firstInstallTime < PROD_DEFAULTS_CUTOFF && firstInstallTime != lastUpdateTime

/**
 * One-time step of the release app when its built-ins moved from the dev servers to production (#354). An existing
 * install keeps its servers and its selection: the production entries are added in front, and the former built-ins
 * become ordinary entries. A fresh install only gets the marker, so that its first update is not taken for an upgrade.
 *
 * An install is existing when it has a stored list or selection, or when [isUpgrade] says so
 * ([isUpgradeFromDevDefaults]): someone who never edited or picked a server has nothing stored.
 */
class EnvironmentDefaultsMigration(
    private val debug: Boolean,
    private val isUpgrade: () -> Boolean,
) : DataMigration<Preferences> {

    override suspend fun shouldMigrate(currentData: Preferences): Boolean =
        !debug && currentData[PROD_DEFAULTS_APPLIED] != true

    override suspend fun migrate(currentData: Preferences): Preferences {
        val result = currentData.toMutablePreferences()
        result[PROD_DEFAULTS_APPLIED] = true
        val json = currentData[ENVIRONMENTS_JSON]
        val selected = currentData[SELECTED_ID]
        if (json == null && selected == null && !isUpgrade()) return result

        val kept = (json?.let(::decode) ?: DEBUG_ENVIRONMENTS).map(::asOrdinaryEntry)
        result[ENVIRONMENTS_JSON] = Json.encodeToString(RELEASE_ENVIRONMENTS + kept)
        result[SELECTED_ID] = selected ?: DEBUG_ENVIRONMENTS.first().id
        return result
    }

    override suspend fun cleanUp() = Unit

    private fun decode(json: String): List<BackendEnvironment>? =
        try {
            Json.decodeFromString<List<BackendEnvironment>>(json)
        } catch (_: Exception) {
            null
        }

    /**
     * A former built-in becomes deletable. Its name stays: it is also the gallery folder saved memes go to
     * ([com.memebrowser.app.util.saveImageToGallery]); the list tells it from the production entry by the address.
     */
    private fun asOrdinaryEntry(env: BackendEnvironment): BackendEnvironment = env.copy(isBuiltIn = false)
}
