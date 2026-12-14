package com.memebrowser.app.ui.drawer

import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import com.memebrowser.app.ui.settings.AccountRow

/**
 * The account at the top of the drawer (A7b D17), the same [AccountRow] as Settings: "Signed in as <name> (<role>)" with
 * "Sign out", or "Not signed in" with "Sign in". Nothing for [AccountRow.Hidden] (built-in dev environments).
 */
@Composable
fun DrawerAccountRow(account: AccountRow, onSignIn: () -> Unit, onSignOut: () -> Unit) {
    if (account == AccountRow.Hidden) return
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 16.dp, vertical = 4.dp)
            .testTag("drawer_account_row"),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        when (account) {
            is AccountRow.SignedIn -> {
                Text(
                    account.label,
                    style = MaterialTheme.typography.bodyMedium,
                    modifier = Modifier.weight(1f).testTag("drawer_account_label"),
                )
                TextButton(onClick = onSignOut, modifier = Modifier.testTag("drawer_sign_out")) { Text("Sign out") }
            }
            AccountRow.SignIn -> {
                Text("Not signed in", style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                TextButton(onClick = onSignIn, modifier = Modifier.testTag("drawer_sign_in")) { Text("Sign in") }
            }
            AccountRow.Hidden -> Unit
        }
    }
}
