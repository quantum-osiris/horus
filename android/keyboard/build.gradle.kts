plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.serialization)
}

/**
 * Standalone OSIRIS NEXUS IME package.
 *
 * This module is deliberately a separate APK from `:app` so the keyboard can ship with **no
 * `android.permission.INTERNET`**. Android grants permissions per package, so a keyboard merged
 * into the main app would inherit the app's network access regardless of what its code does.
 *
 * It depends only on the network-free `:ime-contract` surface. Do not add a dependency on a
 * module that declares INTERNET.
 */
android {
    namespace = "org.osiris.android.keyboard"
    compileSdk = 37

    defaultConfig {
        applicationId = "org.horus.keyboard"
        minSdk = 33
        targetSdk = 37
        versionCode = 1
        versionName = "0.1.0"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    testOptions {
        unitTests.isReturnDefaultValues = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    sourceSets {
        getByName("main") {
            kotlin.srcDirs("src/main/kotlin", "ime", "voice", "devdeck", "privacy")
        }
        getByName("test") {
            kotlin.srcDirs("src/test/kotlin")
        }
        getByName("androidTest") {
            kotlin.srcDirs("src/androidTest/kotlin")
        }
    }
}

kotlin {
    jvmToolchain(17)
}

dependencies {
    implementation(project(":sdk"))
    implementation(project(":dnalang-adapter"))
    implementation(project(":governance"))
    implementation(project(":ime-contract"))
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.autofill)
    implementation(libs.kotlinx.coroutines.core)
    testImplementation(libs.junit)
    androidTestImplementation(libs.androidx.test.ext.junit)
    androidTestImplementation(libs.androidx.test.runner)
}
