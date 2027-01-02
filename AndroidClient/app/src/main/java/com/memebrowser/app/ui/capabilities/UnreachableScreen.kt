package com.memebrowser.app.ui.capabilities

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.memebrowser.app.BuildConfig
import com.memebrowser.app.data.capabilities.CapabilitiesStatus
import com.memebrowser.app.data.model.DEBUG_ENVIRONMENTS

/** Routes that stay usable while the server cannot be reached, so the person can always switch servers. */
internal val UNREACHABLE_EXEMPT_ROUTES = setOf("environments", "settings", "about")

/**
 * A7b D3 (Review Focus 1): the app is replaced by [UnreachableScreen] only when the capabilities failed to load, the
 * selected environment is not a built-in dev one of the debug app (those keep showing every dev entry, as before), and
 * the current route is not one of [UNREACHABLE_EXEMPT_ROUTES]. A null environment id means not restored yet.
 */
internal fun showUnreachable(
    status: CapabilitiesStatus,
    environmentId: String?,
    route: String?,
    debug: Boolean = BuildConfig.DEBUG,
): Boolean =
    status == CapabilitiesStatus.Failed &&
        environmentId != null &&
        !(debug && DEBUG_ENVIRONMENTS.any { it.id == environmentId }) &&
        route !in UNREACHABLE_EXEMPT_ROUTES

object UnreachableTexts {
    const val TITLE = "Can't reach the server."
    const val RETRY = "Try again"
    const val CHANGE_SERVER = "Change server"
}

@Composable
fun UnreachableScreen(onRetry: () -> Unit, onChangeServer: () -> Unit) {
    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(24.dp)
            .testTag("unreachable_screen"),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(
            UnreachableTexts.TITLE,
            style = MaterialTheme.typography.titleMedium,
            textAlign = TextAlign.Center,
        )
        Spacer(Modifier.height(16.dp))
        Button(onClick = onRetry, modifier = Modifier.testTag("unreachable_retry")) { Text(UnreachableTexts.RETRY) }
        Spacer(Modifier.height(8.dp))
        TextButton(onClick = onChangeServer, modifier = Modifier.testTag("unreachable_change_server")) {
            Text(UnreachableTexts.CHANGE_SERVER)
        }
    }
}
