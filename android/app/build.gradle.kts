import java.util.Properties

/**
 * Gemini/Mistral keys for the HORUS keyboard are read at build time from a local env file
 * (default ~/.env.local, override with -Phorus.envFile=...). They are never committed; an absent
 * file or key compiles to an empty string and the keyboard falls back to keys typed in Settings.
 */
fun horusLocalKey(name: String): String {
    if (providers.gradleProperty("horus.labCode").isPresent) return ""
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

// Only the publisher opts in. A locally signed debug APK must keep its own signing channel.
val releaseCode = providers.gradleProperty("horus.releaseCode").orNull?.toInt()
// Independently signed Lab previews must coexist with the publisher's installation.
val labCode = providers.gradleProperty("horus.labCode").orNull?.toInt()
require(labCode == null || (releaseCode == null && labCode in 1..2_100_000_000)) {
    "horus.labCode requires a positive version code and cannot be combined with horus.releaseCode"
}
val releaseKey = if (releaseCode != null) {
    require(releaseCode > 2 && horusRevision?.length == 40)
    rootProject.file("horus-release.pub").readLines().filterNot { it.startsWith("-") }.joinToString("")
} else if (labCode != null) {
    rootProject.file("horus-lab-release.pub").readLines().filterNot { it.startsWith("-") }.joinToString("")
} else ""

android {
    namespace = "org.horus.app"
    compileSdk = 37
    defaultConfig {
        applicationId = if (labCode == null) "org.horus.app" else "org.horus.app.lab"
        manifestPlaceholders["askPermission"] =
            if (labCode == null) "org.horus.permission.ASK" else "org.horus.app.lab.permission.ASK"
        minSdk = 33
        targetSdk = 37
        versionCode = releaseCode ?: labCode ?: 2
        versionName = labCode?.let { "0.3.$it-lab" } ?: releaseCode?.let { "0.3.$it" } ?: "0.3.0-horus-keyboard"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        buildConfigField("String", "HORUS_REVISION", "\"${horusRevision.orEmpty()}\"")
        buildConfigField("String", "HORUS_RELEASE_KEY", "\"$releaseKey\"")
        buildConfigField("String", "HORUS_GEMINI_KEY", "\"${horusLocalKey("GEMINI_API_KEY")}\"")
        buildConfigField("String", "HORUS_MISTRAL_KEY", "\"${horusLocalKey("MISTRAL_API_KEY")}\"")
        // Bearer token for the HORUS :8790 worker when reached over Tailscale (from ~/.env.local, never committed).
        buildConfigField("String", "HORUS_WORKER_TOKEN", "\"${horusLocalKey("HORUS_WORKER_TOKEN")}\"")
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    if (labCode != null) {
        listOf("debug", "release").forEach { sourceSets.getByName(it).res.srcDir("src/lab/res") }
    }
    // Compress published builds to fit GitHub's 100 MiB file limit without dropping any ABI.
    if (releaseCode != null || labCode != null) {
        packaging {
            jniLibs.useLegacyPackaging = true
            dex.useLegacyPackaging = true
        }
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
    implementation(libs.mlkit.text.recognition)
    testImplementation(libs.junit)
    testImplementation(libs.kotlinx.coroutines.test)
    androidTestImplementation(libs.androidx.test.ext.junit)
    androidTestImplementation(libs.androidx.test.runner)
}
