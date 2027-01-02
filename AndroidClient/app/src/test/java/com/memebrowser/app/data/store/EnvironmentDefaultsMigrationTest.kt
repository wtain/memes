package com.memebrowser.app.data.store

import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.mutablePreferencesOf
import com.memebrowser.app.data.model.BackendEnvironment
import com.memebrowser.app.data.model.DEBUG_ENVIRONMENTS
import com.memebrowser.app.data.model.RELEASE_ENVIRONMENTS
import com.memebrowser.app.data.repository.isValidCollectionName
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

class EnvironmentDefaultsMigrationTest {

    @get:Rule
    val folder = TemporaryFolder()

    private val prodIds = listOf("prod-general", "prod-it", "prod-metal")
    private val custom = BackendEnvironment("uuid-1", "Mine", "https://mine.example")

    private fun migration(updated: Boolean = false, debug: Boolean = false) =
        EnvironmentDefaultsMigration(debug = debug, isUpgrade = { updated })

    private fun stored(envs: List<BackendEnvironment>, selected: String? = null) = mutablePreferencesOf().apply {
        this[ENVIRONMENTS_JSON] = Json.encodeToString(envs)
        if (selected != null) this[SELECTED_ID] = selected
    }

    private fun Preferences.environments(): List<BackendEnvironment> = Json.decodeFromString(this[ENVIRONMENTS_JSON]!!)

    @Test
    fun `a debug build is never migrated`() = runTest {
        assertFalse(migration(updated = true, debug = true).shouldMigrate(stored(DEBUG_ENVIRONMENTS)))
    }

    @Test
    fun `a fresh install stores no list and no selection`() = runTest {
        val result = migration().migrate(mutablePreferencesOf())

        assertNull(result[ENVIRONMENTS_JSON])
        assertNull(result[SELECTED_ID])
    }

    @Test
    fun `it runs once, so a fresh install is not taken for an upgrade after its first update`() = runTest {
        val afterInstall = migration().migrate(mutablePreferencesOf())

        assertFalse(migration(updated = true).shouldMigrate(afterInstall))
    }

    @Test
    fun `an updated install with nothing stored keeps the dev servers and stays on General dev`() = runTest {
        val result = migration(updated = true).migrate(mutablePreferencesOf())

        val envs = result.environments()
        assertEquals(prodIds + listOf("builtin-general", "builtin-it", "builtin-metal"), envs.map { it.id })
        // Unchanged: the name is also the gallery folder saved memes go to.
        assertEquals(listOf("General", "IT", "Metal"), envs.drop(3).map { it.name })
        assertTrue(envs.all { isValidCollectionName(it.name) })
        assertEquals(DEBUG_ENVIRONMENTS.map { it.baseUrl }, envs.drop(3).map { it.baseUrl })
        assertTrue(envs.drop(3).none { it.isBuiltIn })
        assertEquals("builtin-general", result[SELECTED_ID])
    }

    @Test
    fun `a stored selection marks an existing install even if it was never updated`() = runTest {
        val result = migration().migrate(mutablePreferencesOf(SELECTED_ID to "builtin-it"))

        assertEquals("builtin-it", result[SELECTED_ID])
        assertTrue(result.environments().any { it.id == "builtin-it" })
    }

    @Test
    fun `a stored list keeps custom entries, edits and the selection`() = runTest {
        val edited = DEBUG_ENVIRONMENTS[1].copy(name = "Work", baseUrl = "http://10.0.0.5:8083")

        val result = migration().migrate(stored(listOf(DEBUG_ENVIRONMENTS[0], edited, custom), selected = "uuid-1"))

        val envs = result.environments()
        assertEquals(prodIds + listOf("builtin-general", "builtin-it", "uuid-1"), envs.map { it.id })
        assertEquals(edited.copy(isBuiltIn = false), envs[4])
        assertEquals(custom, envs[5])
        assertEquals("uuid-1", result[SELECTED_ID])
    }

    @Test
    fun `an unreadable stored list is replaced by the dev and prod entries`() = runTest {
        val result = migration().migrate(mutablePreferencesOf(ENVIRONMENTS_JSON to "not json"))

        assertEquals(RELEASE_ENVIRONMENTS.size + DEBUG_ENVIRONMENTS.size, result.environments().size)
    }

    @Test
    fun `only an updated install made before the production defaults counts as an upgrade`() {
        val before = PROD_DEFAULTS_CUTOFF - 1
        val after = PROD_DEFAULTS_CUTOFF

        assertTrue(isUpgradeFromDevDefaults(firstInstallTime = before, lastUpdateTime = after))
        assertFalse(isUpgradeFromDevDefaults(firstInstallTime = before, lastUpdateTime = before))
        // "Clear storage" keeps both times: a later install must not be taken for an upgrade.
        assertFalse(isUpgradeFromDevDefaults(firstInstallTime = after, lastUpdateTime = after + 1))
    }

    @Test
    fun `DataStore applies the migration before the first read`() = runTest {
        val file = File(folder.root, "settings.preferences_pb")
        val firstJob = Job()
        PreferenceDataStoreFactory.create(scope = CoroutineScope(Dispatchers.IO + firstJob)) { file }
            .edit { it[SELECTED_ID] = "builtin-metal" }
        firstJob.cancel()
        firstJob.join()

        val secondJob = Job()
        val upgraded = PreferenceDataStoreFactory.create(
            migrations = listOf(migration(updated = true)),
            scope = CoroutineScope(Dispatchers.IO + secondJob),
        ) { file }
        val prefs = upgraded.data.first()
        secondJob.cancel()

        assertEquals("builtin-metal", prefs[SELECTED_ID])
        assertEquals(6, prefs.environments().size)
    }
}
