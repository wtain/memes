package com.memebrowser.app.data.repository

import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.auth.SessionStore
import com.memebrowser.app.data.model.BackendEnvironment
import com.memebrowser.app.data.model.DEFAULT_ENVIRONMENTS
import com.memebrowser.app.data.store.EnvironmentStore
import io.mockk.coVerify
import io.mockk.every
import io.mockk.mockk
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.test.runTest
import org.junit.Before
import org.junit.Test

class EnvironmentRepositoryTest {

    private lateinit var store: EnvironmentStore
    private lateinit var urlProvider: UrlProvider
    private lateinit var sessions: SessionStore
    private lateinit var repository: EnvironmentRepository

    @Before
    fun setup() {
        store = mockk(relaxed = true)
        urlProvider = mockk(relaxed = true)
        sessions = mockk(relaxed = true)
        repository = EnvironmentRepository(store, urlProvider, sessions)
    }

    @Test
    fun `restoreSelectedBaseUrl points urlProvider at the persisted selection`() = runTest {
        val selected = BackendEnvironment("builtin-it", "IT", "http://192.168.1.118:8083", true)
        every { store.environments } returns flowOf(DEFAULT_ENVIRONMENTS)
        every { store.selectedEnvironmentId } returns flowOf(selected.id)

        repository.restoreSelectedBaseUrl()

        coVerify(exactly = 1) { urlProvider.setBaseUrl(selected.baseUrl) }
        coVerify(exactly = 1) { urlProvider.setEnvironmentId(selected.id) }
    }

    @Test
    fun `selectEnvironment publishes the environment id and its base url`() = runTest {
        val env = BackendEnvironment("env-x", "X", "https://x.example", false)

        repository.selectEnvironment(env)

        coVerify(exactly = 1) { store.setSelectedEnvironmentId("env-x") }
        coVerify(exactly = 1) { urlProvider.setEnvironmentId("env-x") }
        coVerify(exactly = 1) { urlProvider.setBaseUrl("https://x.example") }
    }

    @Test
    fun `restoreSelectedBaseUrl falls back to the first environment when the persisted id is unknown`() = runTest {
        every { store.environments } returns flowOf(DEFAULT_ENVIRONMENTS)
        every { store.selectedEnvironmentId } returns flowOf("no-longer-exists")

        repository.restoreSelectedBaseUrl()

        coVerify(exactly = 1) { urlProvider.setBaseUrl(DEFAULT_ENVIRONMENTS.first().baseUrl) }
    }

    @Test
    fun `restoreSelectedBaseUrl does nothing when there are no environments`() = runTest {
        every { store.environments } returns flowOf(emptyList())
        every { store.selectedEnvironmentId } returns flowOf("anything")

        repository.restoreSelectedBaseUrl()

        coVerify(exactly = 0) { urlProvider.setBaseUrl(any()) }
    }

    @Test
    fun `updateEnvironment clears the session when the origin changes`() = runTest {
        val env = BackendEnvironment("env-x", "X", "https://x.example", false)
        every { store.environments } returns flowOf(listOf(env))

        repository.updateEnvironment("env-x", "X", "https://y.example")

        coVerify(exactly = 1) { sessions.clear("env-x") }
    }

    @Test
    fun `updateEnvironment keeps the session when the origin is unchanged`() = runTest {
        val env = BackendEnvironment("env-x", "X", "https://x.example", false)
        every { store.environments } returns flowOf(listOf(env))

        repository.updateEnvironment("env-x", "Renamed", "https://x.example:443/")

        coVerify(exactly = 0) { sessions.clear(any()) }
    }

    @Test
    fun `updateEnvironment survives a session store failure`() = runTest {
        val env = BackendEnvironment("env-x", "X", "https://x.example", false)
        every { store.environments } returns flowOf(listOf(env))
        io.mockk.coEvery { sessions.clear(any()) } throws java.io.IOException("disk full")

        repository.updateEnvironment("env-x", "X", "https://y.example")

        coVerify(exactly = 1) { store.saveEnvironments(any()) }
    }

    @Test
    fun `m3_deleteEnvironment deletes the session record of the environment`() = runTest {
        val env = BackendEnvironment("env-x", "X", "https://x.example", false)
        every { store.environments } returns flowOf(listOf(env))

        repository.deleteEnvironment("env-x")

        coVerify(exactly = 1) { store.saveEnvironments(emptyList()) }
        coVerify(exactly = 1) { sessions.clear("env-x") }
    }

    @Test
    fun `deleteEnvironment keeps the session of a built-in environment, which is not deleted`() = runTest {
        every { store.environments } returns flowOf(DEFAULT_ENVIRONMENTS)

        repository.deleteEnvironment(DEFAULT_ENVIRONMENTS.first().id)

        coVerify(exactly = 0) { sessions.clear(any()) }
    }

    @Test
    fun `deleteEnvironment survives a session store failure`() = runTest {
        val env = BackendEnvironment("env-x", "X", "https://x.example", false)
        every { store.environments } returns flowOf(listOf(env))
        io.mockk.coEvery { sessions.clear(any()) } throws java.io.IOException("disk full")

        repository.deleteEnvironment("env-x")

        coVerify(exactly = 1) { store.saveEnvironments(emptyList()) }
    }
}
