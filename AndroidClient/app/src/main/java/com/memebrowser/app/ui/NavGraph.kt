package com.memebrowser.app.ui

import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.navigation.NavController
import androidx.navigation.NavType
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import androidx.navigation.navArgument
import com.memebrowser.app.data.auth.AuthState
import com.memebrowser.app.ui.about.AboutScreen
import com.memebrowser.app.ui.auth.SignInScreen
import com.memebrowser.app.ui.auth.SignInViewModel
import com.memebrowser.app.ui.capabilities.UnreachableScreen
import com.memebrowser.app.ui.capabilities.VisibilityViewModel
import com.memebrowser.app.ui.capabilities.showUnreachable
import com.memebrowser.app.ui.detail.MemeDetailScreen
import com.memebrowser.app.ui.environment.EnvironmentManagerScreen
import com.memebrowser.app.ui.flagged.FlaggedScreen
import com.memebrowser.app.ui.recommendations.RecommendationsScreen
import com.memebrowser.app.ui.search.SearchScreen
import com.memebrowser.app.ui.settings.SettingsScreen
import com.memebrowser.app.ui.settings.accountRow
import com.memebrowser.app.ui.update.StartupUpdateDialogHost
import com.memebrowser.app.ui.statistics.StatisticsScreen
import com.memebrowser.app.ui.suggestions.MySuggestionsScreen
import com.memebrowser.app.ui.sync.SyncScreen
import com.memebrowser.app.ui.trends.TrendsScreen
import com.memebrowser.app.ui.upload.UploadScreen
import java.net.URLEncoder

/** Routes an outside intent may open ([NavGraph]'s `requestedRoute`); anything else is ignored. */
private const val NAV_FADE_MS = 120

private val EXTERNAL_ROUTES = setOf("sync")

/**
 * @param requestedRoute a route asked for by the launching intent (the album-sync notification opens "sync"); opened
 *   once, then [onRequestedRouteHandled] lets the caller clear it so a recomposition or rotation does not navigate again.
 */
@Composable
fun NavGraph(requestedRoute: String? = null, onRequestedRouteHandled: () -> Unit = {}) {
    val navController = rememberNavController()
    LaunchedEffect(requestedRoute) {
        if (requestedRoute == null) return@LaunchedEffect
        if (requestedRoute in EXTERNAL_ROUTES) {
            navController.navigate(requestedRoute) { launchSingleTop = true }
        }
        onRequestedRouteHandled()
    }
    val visibilityViewModel: VisibilityViewModel = hiltViewModel()
    val visibility by visibilityViewModel.visibility.collectAsState()
    val capabilitiesStatus by visibilityViewModel.status.collectAsState()
    val selectedEnvironmentId by visibilityViewModel.environmentId.collectAsState()
    val pageviews: PageviewViewModel = hiltViewModel()
    // Page-visit beacon: best effort, reports the destination route with its arguments stripped.
    DisposableEffect(navController) {
        val listener = NavController.OnDestinationChangedListener { _, destination, _ ->
            destination.route?.let { pageviews.reporter.report(it) }
        }
        navController.addOnDestinationChangedListener(listener)
        onDispose { navController.removeOnDestinationChangedListener(listener) }
    }
    StartupUpdateDialogHost()
    val signIn: SignInViewModel = hiltViewModel()
    val signInState by signIn.state.collectAsState()
    // Sign-in opened from Settings (anonymous browsing allowed); closes itself once signed in.
    var signInRequested by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(signInState.authState) {
        if (signInState.authState !is AuthState.SignedOut) signInRequested = false
    }
    val currentRoute = navController.currentBackStackEntryAsState().value?.destination?.route
    // The gate covers every screen except the server list, so a user stuck on a closed server can switch.
    val showGate = signInState.gateVisible && currentRoute != "environments"
    // A custom server whose capabilities could not be read: nothing about it is known, so no screen of it is shown (D3).
    val unreachableShown = showUnreachable(capabilitiesStatus, selectedEnvironmentId, currentRoute)
    val signInShown = !unreachableShown && (showGate || signInRequested)
    val account = accountRow(signInState.authState)
    val openSignIn = { signInRequested = true }
    val closeSignIn = {
        signInRequested = false
        signIn.dismissMessage()
    }
    Box(modifier = Modifier.fillMaxSize()) {
        NavHost(
            // While sign-in covers it, the screen below must not be reachable by TalkBack either.
            modifier = if (signInShown || unreachableShown) Modifier.clearAndSetSemantics {} else Modifier,
            navController = navController,
            startDestination = "search",
            // Short fades: the default 700 ms leaves the leaving screen (and its Back button) on top of the next
            // screen's buttons for long enough to swallow a quick follow-up tap.
            enterTransition = { fadeIn(tween(NAV_FADE_MS)) },
            exitTransition = { fadeOut(tween(NAV_FADE_MS)) },
            popEnterTransition = { fadeIn(tween(NAV_FADE_MS)) },
            popExitTransition = { fadeOut(tween(NAV_FADE_MS)) },
        ) {
            composable("search") {
                SearchScreen(
                    onMemeClick = { memeId, searchId ->
                        navController.safeNavigate(
                            if (searchId != null) "detail/$memeId?searchId=$searchId" else "detail/$memeId"
                        )
                    },
                    onEnvironmentsClick = { navController.safeNavigate("environments") },
                    onFlaggedClick = { navController.safeNavigate("flagged") },
                    onUploadClick = { navController.safeNavigate("sync") },
                    onSettingsClick = { navController.safeNavigate("settings") },
                    onAboutClick = { navController.safeNavigate("about") },
                    onTrendsClick = { navController.safeNavigate("trends") },
                    onRecommendationsClick = { navController.safeNavigate("recommendations") },
                    onStatisticsClick = { navController.safeNavigate("statistics") },
                    visibility = visibility,
                    account = account,
                    onSignIn = openSignIn,
                    onSignOut = signIn::signOut,
                    onMySuggestionsClick = { navController.safeNavigate("suggestions") },
                )
            }
            // Not in EXTERNAL_ROUTES: only the drawer opens it. The screen shows nothing once the entry is hidden.
            composable("suggestions") {
                MySuggestionsScreen(
                    available = visibility.showMySuggestions,
                    onBack = { navController.safePopBackStack() },
                    onMemeClick = { memeId -> navController.safeNavigate("detail/$memeId") },
                )
            }
            composable(
                route = "detail/{memeId}?source={source}&searchId={searchId}",
                arguments = listOf(
                    navArgument("memeId") { type = NavType.StringType },
                    navArgument("source") { type = NavType.StringType; defaultValue = "image" },
                    navArgument("searchId") { type = NavType.StringType; nullable = true; defaultValue = null }
                )
            ) { backStack ->
                val memeId = backStack.arguments!!.getString("memeId")!!
                MemeDetailScreen(
                    memeId = memeId,
                    visibility = visibility,
                    onBack = { navController.safePopBackStack() },
                    onNavigateToMeme = { id, source ->
                        navController.safeNavigate("detail/$id?source=$source") {
                            popUpTo("detail/{memeId}?source={source}&searchId={searchId}") { inclusive = true }
                        }
                    },
                    onTagClick = { category, value ->
                        navController.getBackStackEntry("search")
                            .savedStateHandle["pending_tag"] = "$category:$value"
                        navController.safePopBackStack()
                    }
                )
            }
            composable("flagged") {
                FlaggedScreen(
                    onBack = { navController.safePopBackStack() },
                    onMemeClick = { memeId -> navController.safeNavigate("detail/$memeId") }
                )
            }
            composable("environments") {
                EnvironmentManagerScreen(
                    onBack = { navController.safePopBackStack() }
                )
            }
            composable("sync") {
                SyncScreen(
                    onBack = { navController.safePopBackStack() },
                    onUploadFiles = { navController.safeNavigate("upload") },
                    // The menu opens a screen on top of Search, so Back goes to Search, not back to Album sync.
                    onNavigate = { route -> navController.safeNavigate(route) { popUpTo("search") } },
                    visibility = visibility,
                    account = account,
                    onSignIn = openSignIn,
                    onSignOut = signIn::signOut,
                )
            }
            // Dev only (A7b plan D11): it posts to /api/uploads, which prod refuses; on prod the web Upload page covers it.
            composable("upload") {
                if (visibility.showUploadFiles) {
                    UploadScreen(onBack = { navController.safePopBackStack() })
                } else {
                    LaunchedEffect(Unit) { navController.safePopBackStack() }
                }
            }
            composable("settings") {
                SettingsScreen(
                    onBack = { navController.safePopBackStack() },
                    onSignIn = openSignIn,
                )
            }
            composable("about") {
                AboutScreen(onBack = { navController.safePopBackStack() })
            }
            composable("trends") {
                TrendsScreen(
                    onBack = { navController.safePopBackStack() },
                    onNavigateToRecommendations = { query ->
                        val encoded = URLEncoder.encode(query, "UTF-8")
                        navController.safeNavigate("recommendations?q=$encoded")
                    }
                )
            }
            composable("statistics") {
                StatisticsScreen(onBack = { navController.safePopBackStack() })
            }
            composable(
                route = "recommendations?q={query}",
                arguments = listOf(navArgument("query") {
                    type = NavType.StringType
                    nullable = true
                    defaultValue = null
                })
            ) {
                RecommendationsScreen(
                    onBack = { navController.safePopBackStack() },
                    onMemeClick = { memeId -> navController.safeNavigate("detail/$memeId") }
                )
            }
        }
        // On top of the NavHost (which must stay composed so navigation works); an opaque Surface blocks the screen below.
        if (unreachableShown) {
            Surface(modifier = Modifier.fillMaxSize()) {
                UnreachableScreen(
                    onRetry = visibilityViewModel::retry,
                    onChangeServer = { navController.safeNavigate("environments") },
                )
            }
        }
        if (signInShown) {
            Surface(modifier = Modifier.fillMaxSize()) {
                SignInScreen(
                    state = signInState,
                    onSignIn = signIn::signIn,
                    onChangeServer = {
                        closeSignIn()
                        navController.safeNavigate("environments")
                    },
                    onClose = if (showGate) null else closeSignIn,
                )
            }
        }
    }
}
