package com.memebrowser.app.data.auth

import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import app.cash.turbine.test
import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.capabilities.CapabilitiesRepository
import com.memebrowser.app.data.model.CapabilitiesAuth
import com.memebrowser.app.data.model.CapabilitiesFeatures
import com.memebrowser.app.data.model.CapabilitiesResponse
import io.mockk.every
import io.mockk.mockk
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.time.Instant

/** M5: the auth state and the capabilities `auth` block come out of ONE emission, so they can never disagree. */
class AuthSnapshotTest {

    @get:Rule
    val tmp = TemporaryFolder()

    private val closed = CapabilitiesAuth("client.apps.example", "closed")
    private val browse = CapabilitiesAuth("client.apps.example", "browse")

    private fun caps(auth: CapabilitiesAuth) = CapabilitiesResponse(
        "prod", "general",
        CapabilitiesFeatures(false, true, false, false, false, false, false, false, false, false, false),
        auth, "anonymous"
    )

    @Test
    fun m5_gateInputsSwitchFromClosedToBrowseInOneEmission() = runTest {
        val capabilities = mockk<CapabilitiesRepository>()
        val answer = MutableStateFlow<CapabilitiesResponse?>(caps(closed))
        every { capabilities.capabilities } returns answer
        val urls = UrlProvider().also {
            it.setEnvironmentId("env-prod")
            it.setBaseUrl("https://prod.example/")
        }
        val sessions = SessionStore(
            PreferenceDataStoreFactory.create(produceFile = { File(tmp.root, "s.preferences_pb") }),
            FakeTokenCipher(), MutableClock(Instant.parse("2026-12-04T10:00:00Z")),
        )
        val repo = AuthRepository(mockk(), sessions, urls, capabilities)

        repo.snapshot.test {
            assertEquals(AuthSnapshot(AuthState.SignedOut, closed), awaitItem())
            answer.value = caps(browse)
            // The very next emission already carries the new block: no (SignedOut, closed) after the switch.
            assertEquals(AuthSnapshot(AuthState.SignedOut, browse), awaitItem())
            cancelAndIgnoreRemainingEvents()
        }
    }
}
