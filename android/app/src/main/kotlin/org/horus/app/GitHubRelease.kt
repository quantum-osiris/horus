package org.horus.app

import java.security.GeneralSecurityException
import java.security.KeyFactory
import java.security.Signature
import java.security.spec.X509EncodedKeySpec
import java.util.Base64
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.SerializationException

internal val githubBuild get() = BuildConfig.HORUS_RELEASE_KEY.isNotEmpty()

internal data class GitHubRelease(val revision: String, val digest: String, val code: Int = 0) {
    init {
        require(revision.matches(Regex("[a-f0-9]{40}")) && digest.matches(Regex("[a-f0-9]{64}")))
    }
}

@Serializable
private data class ReleaseResponse(
    @SerialName("tag_name") val tag: String,
    val draft: Boolean,
    val prerelease: Boolean,
    val body: String,
    val assets: List<Asset>,
)

@Serializable
private data class Asset(val name: String, val state: String, val digest: String? = null)

// The signature binds the CLI commit and the APK together. Never execute release notes or
// trust an arbitrary asset URL, even if GitHub's response or repository contents change.
private val manifest = Regex(
    """<!-- (horus-android-v1 ([1-9][0-9]{0,9}) ([a-f0-9]{40}) ([a-f0-9]{64})) ([a-zA-Z0-9+/=]{128,1024}) -->""",
)

internal fun parseRelease(
    json: String,
    installed: String,
    installedCode: Int,
    publicKey: String,
): GitHubRelease? {
    if (json.length > 65_536) return null
    val release = try {
        updateJson.decodeFromString<ReleaseResponse>(json)
    } catch (_: SerializationException) {
        return null
    }
    if (release.draft || release.prerelease) return null
    val signed = parseSignedNote(release.body, installed, installedCode, publicKey) ?: return null
    if (release.tag != "android-${signed.revision}") return null
    val apk = release.assets.singleOrNull { it.name == "HORUS.apk" } ?: return null
    if (apk.state != "uploaded" || (apk.digest != null && apk.digest != "sha256:${signed.digest}")) return null
    return signed
}

internal fun newestSigned(first: GitHubRelease?, second: GitHubRelease?): GitHubRelease? = when {
    first == null -> second
    second == null -> first
    first.code == second.code && first != second -> null
    first.code >= second.code -> first
    else -> second
}

internal fun parseSignedNote(body: String, installed: String, installedCode: Int, publicKey: String): GitHubRelease? {
    if (body.length > 65_536) return null
    val (payload, version, revision, digest, signature) =
        manifest.findAll(body).singleOrNull()?.destructured ?: return null
    val code = version.toIntOrNull() ?: return null
    if (code < installedCode || (code == installedCode) != (revision == installed)) return null
    val verified = try {
        val base64 = Base64.getDecoder()
        val key = KeyFactory.getInstance("RSA").generatePublic(X509EncodedKeySpec(base64.decode(publicKey)))
        Signature.getInstance("SHA256withRSA").run {
            initVerify(key)
            update(payload.toByteArray(Charsets.US_ASCII))
            verify(base64.decode(signature))
        }
    } catch (_: GeneralSecurityException) {
        false
    } catch (_: IllegalArgumentException) {
        false
    }
    return if (verified) GitHubRelease(revision, digest, code) else null
}
