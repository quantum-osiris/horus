package org.horus.app

import android.os.SystemClock
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.io.IOException
import java.net.URL
import javax.net.ssl.HttpsURLConnection
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.Json

private const val MAIN_REF = "https://api.github.com/repos/quantum-osiris/horus/git/ref/heads/main"
private const val LAB_RELEASES = "https://api.github.com/repos/quantum-osiris/horus/releases?per_page=20"
private const val RELEASE = "https://api.github.com/repos/quantum-osiris/horus/releases/latest"
private const val DOWNLOADS = "https://raw.githubusercontent.com/quantum-osiris/horus/android-downloads/update.txt"
private const val MAX_RESPONSE = 16_384
private val sha = Regex("[a-f0-9]{40}")
internal val updateJson = Json { ignoreUnknownKeys = true }

@Serializable
private data class GitRef(val ref: String, @SerialName("object") val target: GitTarget)

@Serializable
private data class GitTarget(val type: String, val sha: String)

internal fun parseMainRef(body: String): String? {
    if (body.length > MAX_RESPONSE) return null
    val ref = try {
        updateJson.decodeFromString<GitRef>(body)
    } catch (_: SerializationException) {
        return null
    }
    return ref.target.sha.takeIf {
        ref.ref == "refs/heads/main" && ref.target.type == "commit" && sha.matches(it)
    }
}

internal data class MainRevision(
    val installed: String,
    val latest: String? = null,
    val checking: Boolean = false,
    val error: String? = null,
    val release: GitHubRelease? = null,
) {
    val installedLabel get() = installed.take(10).ifBlank { "Unknown" } +
        if (installed.endsWith("-dirty")) " (modified)" else ""
    val latestLabel get() = latest?.take(10) ?: if (checking) "Checking…" else "Unavailable"
    private val target get() = release?.revision ?: latest
    val current get() = error == null && target != null && target == installed
    val available get() = error == null && target != null && sha.matches(installed) && !current
    val status get() = when {
        checking -> "Checking GitHub…"
        error != null -> error
        current && release != null && latest != null && latest != installed -> "Latest APK installed · main differs"
        current && release != null -> "Latest APK installed"
        current -> "Up to date"
        available -> "Update available"
        installed.isBlank() -> "Installed commit unknown"
        else -> "Locally modified build"
    }
}

private class RateLimited : IOException()

private fun githubText(url: String, limit: Int): String? {
    return try {
        val request = URL(url).openConnection() as HttpsURLConnection
        try {
            request.connectTimeout = 5_000
            request.readTimeout = 5_000
            request.instanceFollowRedirects = false
            request.useCaches = false
            request.setRequestProperty("User-Agent", "HORUS-Android")
            request.setRequestProperty("Accept", if (url == DOWNLOADS) "text/plain" else "application/vnd.github+json")
            when (request.responseCode) {
                200 -> request.inputStream.bufferedReader(Charsets.UTF_8).use { reader ->
                    val buffer = CharArray(limit + 1)
                    var count = 0
                    while (count < buffer.size) {
                        val n = reader.read(buffer, count, buffer.size - count)
                        if (n < 0) break
                        count += n
                    }
                    if (count > limit) null else String(buffer, 0, count)
                }
                403, 429 -> throw RateLimited()
                else -> null
            }
        } finally {
            request.disconnect()
        }
    } catch (e: RateLimited) {
        throw e
    } catch (_: IOException) {
        null
    }
}

private fun readMain(installed: String): MainRevision {
    val unavailable = MainRevision(installed, error = "Couldn’t check GitHub. Check your connection and retry.")
    var limited = false
    fun read(url: String, limit: Int) = try {
        githubText(url, limit)
    } catch (_: RateLimited) {
        limited = true
        null
    }
    val latest = read(MAIN_REF, MAX_RESPONSE)?.let(::parseMainRef)
    val rateError = "GitHub limited update checks. Try again later."
    if (!githubBuild) return latest?.let { MainRevision(installed, it) }
        ?: if (limited) unavailable.copy(error = rateError) else unavailable
    val key = BuildConfig.HORUS_RELEASE_KEY
    val code = BuildConfig.VERSION_CODE
    val target = if (labPreviewBuild) {
        read(LAB_RELEASES, LAB_RESPONSE_LIMIT)?.let { parseLabReleases(it, installed, code, key) }
    } else {
        val mirror = read(DOWNLOADS, 2048)?.let { parseSignedNote(it, installed, code, key) }
        val release = read(RELEASE, 65_536)?.let { parseRelease(it, installed, code, key) }
        newestSigned(release, mirror)
    } ?: return MainRevision(installed, latest, error = if (limited) rateError
            else "Couldn’t verify the GitHub APK. Check again later.")
    return MainRevision(installed, latest, release = target)
}

/** Called on the main thread. Coalesce activity restarts and quick round trips to Termux. */
internal class MainRevisionCheck(
    private val installed: String,
    private val now: () -> Long = { SystemClock.elapsedRealtime() },
    private val fetch: (String) -> MainRevision = ::readMain,
) {
    var state by mutableStateOf(MainRevision(installed))
        private set
    private var lastCheck: Long? = null

    suspend fun check(manual: Boolean = false) {
        if (state.checking) return
        val last = lastCheck
        if (!manual && last != null && now() - last < 60_000) return
        val previous = state
        state = MainRevision(installed, checking = true)
        try {
            state = withContext(Dispatchers.IO) { fetch(installed) }
            lastCheck = now()
        } finally {
            if (state.checking) state = previous
        }
    }
}
