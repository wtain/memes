package com.memebrowser.app.ui

import androidx.lifecycle.Lifecycle
import androidx.navigation.NavController
import androidx.navigation.NavOptionsBuilder

/** True while the current screen is fully shown, i.e. not still animating in or out of a previous navigation. */
private fun NavController.isSettled(): Boolean =
    currentBackStackEntry?.lifecycle?.currentState == Lifecycle.State.RESUMED

/**
 * Pops the current destination once. A fast second tap on a Back button arrives while the screen is still animating
 * out (its button is still on screen, at the same spot as the Search menu button), so a plain `popBackStack()` would
 * pop the start destination too and leave an empty NavHost: a white screen. Ignored unless the current entry is
 * RESUMED (not already leaving) and there is a screen below it.
 */
internal fun NavController.safePopBackStack() {
    if (!isSettled() || previousBackStackEntry == null) return
    popBackStack()
}

/** Navigates once per settled screen: a double tap on a menu item no longer pushes the same screen twice. */
internal fun NavController.safeNavigate(route: String, builder: NavOptionsBuilder.() -> Unit = {}) {
    if (!isSettled()) return
    navigate(route, builder)
}
