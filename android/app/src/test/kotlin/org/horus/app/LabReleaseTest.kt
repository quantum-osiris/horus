// SPDX-License-Identifier: Apache-2.0
package org.horus.app

import java.security.KeyPairGenerator
import java.security.Signature
import java.util.Base64
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class LabReleaseTest {
    private val current = "a".repeat(40)
    private val next = "b".repeat(40)
    private val digest = "c".repeat(64)

    private fun release(code: Int, revision: String, prefix: String = "horus-android-lab-v1"): String {
        val payload = "$prefix $code $revision $digest"
        val proof = Signature.getInstance("SHA256withRSA").run {
            initSign(keys.private)
            update(payload.toByteArray(Charsets.US_ASCII))
            Base64.getEncoder().encodeToString(sign())
        }
        return """{"tag_name":"horus-lab-0.3.$code","prerelease":true,"draft":false,
            "body":"<!-- $payload $proof -->","assets":[{"name":"HORUS-Lab-Preview-$code.apk",
            "state":"uploaded","digest":"sha256:$digest"}]}"""
    }

    private fun parse(vararg entries: String) =
        parseLabReleases(entries.joinToString(",", "[", "]"), current, 306, key)

    @Test
    fun signedLabBuildAllowsInitialCliSyncAndChoosesNewestRegardlessOfListOrder() {
        val sync = release(306, current)
        val update = release(316, next)
        assertEquals(GitHubRelease(current, digest, 306), parse(sync))
        assertEquals(GitHubRelease(next, digest, 316), parse("null", update, "{}", sync))
        assertEquals(GitHubRelease(next, digest, 316), parse(sync, update))
        assertNull(parse(update, release(316, "d".repeat(40))))
        assertNull(parse(release(305, next)))
        assertNull(parse(release(306, next)))
        assertNull(parse(release(316, current)))
    }

    @Test
    fun wrongChannelSignerTagAssetOrSignedContentCannotSelectAnUpdate() {
        val entry = release(316, next)
        for (bad in listOf(
            release(316, next, "horus-android-v1"), entry.replace("true", "false"),
            entry.replace("false", "true"), entry.replace("0.3.316", "0.3.317"),
            entry.replace("Preview-316.apk", "Preview-317.apk"), entry.replace("uploaded", "open"),
            entry.replace("sha256:$digest", "sha256:" + "e".repeat(64)), entry.replace(next, current),
            entry.replace(next, "e".repeat(40)), entry.replace(digest, "d".repeat(64)),
            entry.replace("horus-android-lab-v1", "horus-android-v1"),
        )) assertNull(parse(bad))
        assertNull(parseLabReleases("[$entry]", current, 306, "bad key"))
        assertNull(parseLabReleases("[$entry]" + " ".repeat(LAB_RESPONSE_LIMIT), current, 306, key))
        assertNull(parseLabReleases("{", current, 306, key))
        assertNull(parseRelease(entry, current, 306, key))
        assertNull(parseSignedNote(entry, current, 306, key))
    }

    companion object {
        private val keys = KeyPairGenerator.getInstance("RSA").apply { initialize(2048) }.generateKeyPair()
        private val key = Base64.getEncoder().encodeToString(keys.public.encoded)
    }
}
