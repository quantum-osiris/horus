plugins {
    alias(libs.plugins.android.library)
    alias(libs.plugins.kotlin.serialization)
}

/**
 * Network-free contract surface shared by `:app` and the standalone `:keyboard` IME package.
 *
 * This module MUST NOT declare `android.permission.INTERNET` and MUST NOT depend on a module
 * that does. It carries data contracts, preferences and pure logic only. Keeping it here is what
 * lets `:keyboard` ship as its own APK without an INTERNET grant while `:app` keeps network access.
 */
android {
    namespace = "org.osiris.android.imecontract"
    compileSdk = 37

    defaultConfig {
        minSdk = 33
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    sourceSets {
        getByName("main") {
            kotlin.srcDirs("src/main/kotlin")
        }
        getByName("test") {
            kotlin.srcDirs("src/test/kotlin")
        }
    }
}

kotlin {
    jvmToolchain(17)
}

dependencies {
    api(project(":sdk"))
    api(project(":governance"))
    implementation(libs.androidx.core.ktx)
    testImplementation(libs.junit)
}
