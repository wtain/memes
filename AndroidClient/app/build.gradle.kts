import java.util.Base64
import java.time.format.DateTimeFormatter
import java.time.LocalDateTime

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.hilt)
    alias(libs.plugins.ksp)
}

android {
    namespace = "com.memebrowser.app"
    // 37.1: Compose 1.13 (BOM 2026.11.01) requires compileSdk 37.1 or later. Only the compile-time API level; minSdk and targetSdk are unchanged.
    compileSdk {
        version = release(37) { minorApiLevel = 1 }
    }

    defaultConfig {
        applicationId = "com.memebrowser.app"
        minSdk = 29
        targetSdk = 35
        // CI passes its run number, so every build is newer than the one before it (an update, not a downgrade).
        versionCode = System.getenv("ANDROID_VERSION_CODE")?.toIntOrNull() ?: 1
        versionName = System.getenv("ANDROID_VERSION") ?: "dev"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        buildConfigField("String", "ANDROID_VERSION", "\"${System.getenv("ANDROID_VERSION") ?: "dev"}\"")
        // GitHub release channel the in-app update check follows (UpdateManager); debug overrides it below.
        buildConfigField("String", "UPDATE_TAG_PREFIX", "\"android-v\"")
    }

    signingConfigs {
        // A committed debug key (the well-known android/androiddebugkey credentials, no secret): CI builds are all signed
        // with the SAME key, so Play Protect and the installer see one publisher and a build updates the previous one.
        getByName("debug") {
            storeFile = file("debug.keystore")
            storePassword = "android"
            keyAlias = "androiddebugkey"
            keyPassword = "android"
        }
        create("release") {
            val keystoreB64 = System.getenv("ANDROID_KEYSTORE_BASE64")
            if (keystoreB64 != null) {
                val ksFile = layout.buildDirectory.file("release.keystore").get().asFile
                ksFile.parentFile.mkdirs()
                ksFile.writeBytes(Base64.getDecoder().decode(keystoreB64))
                storeFile = ksFile
                storePassword = System.getenv("ANDROID_STORE_PASSWORD")
                keyAlias = System.getenv("ANDROID_KEY_ALIAS")
                keyPassword = System.getenv("ANDROID_KEY_PASSWORD")
            }
        }
    }

    buildTypes {
        // Debug installs as its own app next to the release one (owner, 2026-12-05): package com.memebrowser.app.debug,
        // launcher name "Meme Browser (debug)" (src/debug/res/values/strings.xml). Google sign-in needs an Android OAuth
        // client for this package too (deploy/prod/README.md, "Google sign-in").
        debug {
            applicationIdSuffix = ".debug"
            versionNameSuffix = "-debug"
            // Debug builds update only from the debug pre-releases (android-release.yml), never to the release package.
            buildConfigField("String", "UPDATE_TAG_PREFIX", "\"android-debug-v\"")
        }
        release {
            isMinifyEnabled = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
            val hasSigning = System.getenv("ANDROID_KEYSTORE_BASE64") != null
            signingConfig = if (hasSigning) signingConfigs.getByName("release") else null
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    packaging {
        resources.excludes += setOf(
            "META-INF/LICENSE.md",
            "META-INF/LICENSE-notice.md",
            "META-INF/NOTICE.md",
        )
    }

    // The exported Room schemas, read by MigrationTestHelper in androidTest (TrackerMigrationTest).
    sourceSets {
        getByName("androidTest") {
            assets.directories.add("$projectDir/schemas")
        }
    }

    testOptions {
        unitTests {
            isReturnDefaultValues = true
        }
    }

}

ksp {
    arg("room.schemaLocation", "$projectDir/schemas")
}

// concurrent-futures:1.1.0 is pinned strictly by the Compose BOM (2024.10.00);
// androidx.test.ext:junit 1.3.0+ requires 1.2.0. Force it to unblock test dep upgrades.
configurations.all {
    @Suppress("DEPRECATION")
    resolutionStrategy.force("androidx.concurrent:concurrent-futures:1.3.0")
}

androidComponents {
    onVariants { variant ->
        val timestamp = LocalDateTime.now().format(DateTimeFormatter.ofPattern("yyyyMMdd-HHmmss"))
        val buildTypeName = variant.buildType ?: "debug"
        variant.outputs.forEach { output ->
            output.outputFileName.set(
                output.versionName.map { vn -> "memebrowser-${vn ?: "dev"}-$buildTypeName-$timestamp.apk" }
            )
        }
    }
}

// Dagger/Hilt bundles a kotlin-metadata-jvm older than the Kotlin compiler, which then fails in hiltJavaCompile.
// Remove once a Hilt release reads this Kotlin version's metadata.
configurations.configureEach {
    resolutionStrategy.force(libs.kotlin.metadata.jvm.get().toString())
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.ui.graphics)
    implementation(libs.androidx.compose.ui.tooling.preview)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.compose.material.icons.extended)
    implementation(libs.androidx.navigation.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.datastore.preferences)
    implementation(libs.room.runtime)
    implementation(libs.room.ktx)
    ksp(libs.room.compiler)

    implementation(libs.hilt.android)
    ksp(libs.hilt.compiler)
    compileOnly(libs.error.prone.annotations)
    implementation(libs.hilt.navigation.compose)

    implementation(libs.retrofit)
    implementation(libs.retrofit.kotlinx.serialization)
    implementation(libs.okhttp)
    implementation(libs.okhttp.logging)
    implementation(libs.androidx.credentials)
    implementation(libs.androidx.credentials.play.services.auth)
    implementation(libs.googleid)

    implementation(libs.coil.compose)

    implementation(libs.kotlinx.serialization.json)

    implementation(libs.telephoto.zoomable)
    implementation(libs.telephoto.zoomable.coil)

    debugImplementation(libs.androidx.compose.ui.tooling)
    debugImplementation(libs.androidx.compose.ui.test.manifest)

    // Unit tests (JVM)
    testImplementation(libs.junit4)
    testImplementation(libs.mockwebserver)
    testImplementation(libs.okhttp.tls)
    testImplementation(libs.mockk)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.turbine)
    testImplementation(libs.arch.core.testing)

    // Instrumented tests (device/emulator)
    androidTestImplementation(libs.mockk.android)
    androidTestImplementation(libs.androidx.test.ext.junit)
    androidTestImplementation(libs.androidx.test.runner)
    androidTestImplementation(libs.androidx.test.rules)
    androidTestImplementation(platform(libs.androidx.compose.bom))
    androidTestImplementation(libs.androidx.compose.ui.test.junit4)
    androidTestImplementation(libs.coil.test)
    androidTestImplementation(libs.room.testing)
}