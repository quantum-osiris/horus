import java.util.Properties

/**
 * Gemini/Mistral keys for the HORUS keyboard are read at build time from a local env file
 * (default ~/.env.local, override with -Phorus.envFile=...). They are never committed; an absent
 * file or key compiles to an empty string and the keyboard falls back to keys typed in Settings.
 */
fun horusLocalKey(name: String): String {
    val path = (project.findProperty("horus.envFile") as String?)
        ?: "${System.getProperty("user.home")}/.env.local"
    val f = file(path)
    if (!f.isFile) return ""
    val props = Properties()
    f.readLines().forEach { line ->
        val t = line.trim().removePrefix("export ").trim()
        val i = t.indexOf('=')
        if (i > 0 && !t.startsWith("#")) props[t.substring(0, i).trim()] = t.substring(i + 1).trim().trim('"', '\'')
    }
    return (props[name] as String?).orEmpty().replace("\\", "").replace("\"", "")
}

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.kotlin.serialization)
}

// Capture the checkout at build time. A fetched or built APK may never be installed.
val horusRevision = if (rootProject.file("../.git").exists()) {
    runCatching {
        providers.exec {
            workingDir(rootProject.projectDir.parentFile)
            commandLine("git", "describe", "--always", "--abbrev=40", "--dirty", "--match", "")
        }.standardOutput.asText.get().trim()
    }.getOrNull()?.takeIf { it.matches(Regex("[0-9a-f]{40}(-dirty)?")) }
} else null

android {
    namespace = "org.horus.app"
    compileSdk = 37
    defaultConfig {
        applicationId = "org.horus.app"
        minSdk = 33
        targetSdk = 37
        versionCode = 2
        versionName = "0.3.0-horus-keyboard"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        buildConfigField("String", "HORUS_REVISION", "\"${horusRevision.orEmpty()}\"")
        buildConfigField("String", "HORUS_GEMINI_KEY", "\"${horusLocalKey("GEMINI_API_KEY")}\"")
        buildConfigField("String", "HORUS_MISTRAL_KEY", "\"${horusLocalKey("MISTRAL_API_KEY")}\"")
        // Bearer token for the HORUS :8790 worker when reached over Tailscale (from ~/.env.local, never committed).
        buildConfigField("String", "HORUS_WORKER_TOKEN", "\"${horusLocalKey("HORUS_WORKER_TOKEN")}\"")
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures { compose = true; buildConfig = true }
    testOptions {
        unitTests.isReturnDefaultValues = true
    }
}

kotlin {
    jvmToolchain(17)
}

dependencies {
    implementation(project(":sdk"))
    implementation(project(":dnalang-adapter"))
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.window)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.compose.material.icons.extended)
    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.kotlinx.serialization.json)
    implementation(project(":governance"))
    implementation(project(":execution"))
    implementation(project(":ime-contract"))
    implementation(libs.androidx.datastore.preferences)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.litertlm.android)
    implementation(libs.bouncycastle.bcprov)
    testImplementation(libs.junit)
    testImplementation(libs.kotlinx.coroutines.test)
    androidTestImplementation(libs.androidx.test.ext.junit)
    androidTestImplementation(libs.androidx.test.runner)
}
