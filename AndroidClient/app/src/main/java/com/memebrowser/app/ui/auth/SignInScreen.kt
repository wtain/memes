package com.memebrowser.app.ui.auth

import android.app.Activity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.LocalActivity
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp

/**
 * Full-screen sign-in. As the gate (closed prod, signed out) [onClose] is null: nothing else is reachable except
 * [onChangeServer]. Opened from Settings it has a Back button.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SignInScreen(
    state: SignInUiState,
    onSignIn: (Activity) -> Unit,
    onChangeServer: () -> Unit,
    onClose: (() -> Unit)? = null,
) {
    val activity = LocalActivity.current
    // Gate: Back leaves the app (the hidden screens below must never be popped); optional sign-in: Back closes it.
    BackHandler(onBack = signInBackAction(onClose) { activity?.finish() })
    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Sign in") },
                navigationIcon = {
                    if (onClose != null) {
                        IconButton(onClick = onClose) {
                            Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "Back")
                        }
                    }
                }
            )
        }
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .padding(24.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Text(
                if (state.invitedOnly) "This server is for invited users. Sign in with your Google account."
                else "Sign in with your Google account.",
                style = MaterialTheme.typography.bodyLarge,
                textAlign = TextAlign.Center,
            )
            if (!state.signInAvailable) {
                Text(
                    SignInMessages.NOT_SET_UP,
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.error,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.testTag("sign_in_not_set_up"),
                )
            } else if (state.insecureServer) {
                Text(
                    SignInMessages.INSECURE_SERVER,
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.error,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.testTag("sign_in_insecure_server"),
                )
            } else if (state.inProgress) {
                CircularProgressIndicator()
            } else {
                Button(
                    onClick = { activity?.let(onSignIn) },
                    enabled = activity != null,
                    modifier = Modifier.testTag("sign_in_button"),
                ) { Text("Sign in with Google") }
            }
            state.message?.takeUnless { state.insecureServer && it == SignInMessages.INSECURE_SERVER }?.let {
                Text(
                    it,
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.error,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.testTag("sign_in_message"),
                )
            }
            TextButton(onClick = onChangeServer) { Text("Choose another server") }
        }
    }
}

/** The Back action of [SignInScreen]: [onClose] when the sign-in is optional, else (the gate) [finishApp]. */
internal fun signInBackAction(onClose: (() -> Unit)?, finishApp: () -> Unit): () -> Unit = onClose ?: finishApp
