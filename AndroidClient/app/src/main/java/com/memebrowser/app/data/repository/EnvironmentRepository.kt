package com.memebrowser.app.data.repository

import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.auth.AuthRepository
import com.memebrowser.app.data.auth.SessionStore
import kotlinx.coroutines.CancellationException
import com.memebrowser.app.data.model.BackendEnvironment
import com.memebrowser.app.data.model.DEFAULT_ENVIRONMENTS
import com.memebrowser.app.data.store.EnvironmentStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import java.util.UUID
import javax.inject.Inject
import javax.inject.Singleton

data class EnvironmentWithSelection(
    val environment: BackendEnvironment,
    val isSelected: Boolean
)

@Singleton
open class EnvironmentRepository @Inject constructor(
    private val store: EnvironmentStore,
    private val urlProvider: UrlProvider,
    private val sessions: SessionStore,
) {
    val environmentsWithSelection: Flow<List<EnvironmentWithSelection>> =
        combine(store.environments, store.selectedEnvironmentId) { envs, selectedId ->
            envs.map { EnvironmentWithSelection(it, it.id == selectedId) }
        }

    val selectedEnvironmentId: Flow<String> = store.selectedEnvironmentId

    val selectedEnvironmentName: Flow<String> = combine(store.environments, store.selectedEnvironmentId) { envs, selectedId ->
        envs.find { it.id == selectedId }?.name ?: DEFAULT_ENVIRONMENTS.first().name
    }

    suspend fun selectEnvironment(env: BackendEnvironment) {
        store.setSelectedEnvironmentId(env.id)
        urlProvider.setEnvironmentId(env.id)
        urlProvider.setBaseUrl(env.baseUrl)
    }

    /**
     * Points [urlProvider] at whatever environment was persisted from a previous session.
     * [UrlProvider] only holds its base URL in memory, so without this the app falls back to
     * its hardcoded default on every process restart, ignoring the user's last selection.
     */
    suspend fun restoreSelectedBaseUrl() {
        val envs = store.environments.first()
        val selectedId = store.selectedEnvironmentId.first()
        val env = envs.find { it.id == selectedId } ?: envs.firstOrNull() ?: return
        urlProvider.setEnvironmentId(env.id)
        urlProvider.setBaseUrl(env.baseUrl)
    }

    suspend fun addEnvironment(name: String, baseUrl: String) {
        val current = store.environments.first()
        val new = BackendEnvironment(
            id = UUID.randomUUID().toString(),
            name = name,
            baseUrl = baseUrl,
            isBuiltIn = false
        )
        store.saveEnvironments(current + new)
    }

    /**
     * When the edit changes the environment's origin (`scheme://host:port`), its stored session is dropped: it was signed
     * in on the old origin and is never sent to the new one ([AuthRepository.state] already reads it as signed out).
     */
    suspend fun updateEnvironment(id: String, name: String, baseUrl: String) {
        val current = store.environments.first()
        val oldOrigin = current.find { it.id == id }?.let { AuthRepository.originOf(it.baseUrl) }
        store.saveEnvironments(current.map { env ->
            if (env.id == id) env.copy(name = name, baseUrl = baseUrl) else env
        })
        if (oldOrigin != null && oldOrigin != AuthRepository.originOf(baseUrl)) {
            clearSession(id)
        }
    }

    suspend fun deleteEnvironment(id: String) {
        val current = store.environments.first()
        val removed = current.any { it.id == id && !it.isBuiltIn }
        store.saveEnvironments(current.filter { it.id != id || it.isBuiltIn })
        if (removed) clearSession(id)
    }

    /** Deletes the environment's session record; a storage failure is swallowed (the record expires, nothing reads it). */
    private suspend fun clearSession(id: String) {
        try {
            sessions.clear(id)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // Storage failure: the record is already forgotten in memory and expires on disk.
        }
    }
}