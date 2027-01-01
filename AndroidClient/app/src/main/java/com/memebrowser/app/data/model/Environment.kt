package com.memebrowser.app.data.model

import com.memebrowser.app.BuildConfig
import kotlinx.serialization.Serializable

@Serializable
data class BackendEnvironment(
    val id: String,
    val name: String,
    val baseUrl: String,
    val isBuiltIn: Boolean = false
)

/** The production servers (deploy/prod/README.md, "Public hostnames"): the release app's built-ins. */
val RELEASE_ENVIRONMENTS = listOf(
    BackendEnvironment(id = "prod-general", name = "General", baseUrl = "https://general.ramiz.fyi", isBuiltIn = true),
    BackendEnvironment(id = "prod-it", name = "IT", baseUrl = "https://it.ramiz.fyi", isBuiltIn = true),
    BackendEnvironment(id = "prod-metal", name = "Metal", baseUrl = "https://metal.ramiz.fyi", isBuiltIn = true),
)

/**
 * The owner's dev servers: the debug app's built-ins. The release app only needs them to keep an upgraded install's
 * servers ([com.memebrowser.app.data.store.EnvironmentDefaultsMigration]).
 */
val DEBUG_ENVIRONMENTS = listOf(
    BackendEnvironment(id = "builtin-general", name = "General", baseUrl = "http://192.168.1.118:8082", isBuiltIn = true),
    BackendEnvironment(id = "builtin-it", name = "IT", baseUrl = "http://192.168.1.118:8083", isBuiltIn = true),
    BackendEnvironment(id = "builtin-metal", name = "Metal", baseUrl = "http://192.168.1.118:8081", isBuiltIn = true),
)

fun defaultEnvironments(debug: Boolean): List<BackendEnvironment> = if (debug) DEBUG_ENVIRONMENTS else RELEASE_ENVIRONMENTS

/** This build's built-in environments; the first is selected when nothing else is. */
val DEFAULT_ENVIRONMENTS: List<BackendEnvironment> = defaultEnvironments(BuildConfig.DEBUG)
