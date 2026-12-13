package com.memebrowser.app.ui

import androidx.lifecycle.Lifecycle
import androidx.navigation.NavController
import androidx.navigation.NavOptionsBuilder

/** The current screen is on screen (it may still be animating in); a screen that is leaving is not. */
private fun NavController.hasLiveScreen(): Boolean =
    currentBackStackEntry?.lifecycle?.currentState?.isAtLeast(Lifecycle.State.STARTED) == true

/**
 * Pops the current destination, never the start destination. A fast second tap on a Back button arrives while the
 * screen is still animating out, so a plain `popBackStack()` would pop Search too and leave an empty NavHost: a
 * white screen. It does NOT wait for a transition to finish, so a quick Back right after opening a screen still works.
 */
internal fun NavController.safePopBackStack() {
    if (!hasLiveScreen() || previousBackStackEntry == null) return
    popBackStack()
}

/** Navigates, unless the argument-less [route] is already the current screen (a double tap on a menu item). */
internal fun NavController.safeNavigate(route: String, builder: NavOptionsBuilder.() -> Unit = {}) {
    if (!hasLiveScreen() || currentBackStackEntry?.destination?.route == route) return
    navigate(route, builder)
}
