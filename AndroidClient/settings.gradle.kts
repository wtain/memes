pluginManagement {
    repositories {
        google()
        mavenCentral()
        // Fallback for CI: Maven Central answers HTTP 429 to shared runner addresses now and then (Google's own mirror of Central).
        maven("https://maven-central.storage-download.googleapis.com/maven2/")
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
        // Fallback for CI: Maven Central answers HTTP 429 to shared runner addresses now and then (Google's own mirror of Central).
        maven("https://maven-central.storage-download.googleapis.com/maven2/")
    }
}

rootProject.name = "MemeBrowser"
include(":app")