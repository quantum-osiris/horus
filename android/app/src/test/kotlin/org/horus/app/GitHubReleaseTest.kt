package org.horus.app

import java.security.KeyPairGenerator
import java.security.Signature
import java.util.Base64
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class GitHubReleaseTest {
    private val revision = "a".repeat(40)
    private val other = "b".repeat(40)
    private val digest = "c".repeat(64)
    private val payload = "horus-android-v1 282 $revision $digest"
    private val signature = Base64.getEncoder().encodeToString(Signature.getInstance("SHA256withRSA").run {
        initSign(keys.private)
        update(payload.toByteArray())
        sign()
    })
    private val manifest = "<!-- $payload $signature -->"
    private val asset = """{"name":"HORUS.apk","state":"uploaded","digest":"sha256:$digest"}"""
    private val response = """{
        "tag_name":"android-$revision", "prerelease":false, "draft":false,
        "assets":[$asset], "body":"notes $manifest", "ignored":true
    }"""
    private fun parse(body: String = response, installed: String = other, code: Int = 281) =
        parseRelease(body, installed, code, Base64.getEncoder().encodeToString(keys.public.encoded))

    @Test
    fun verifiedReleaseDeterminesTheTargetEvenWhenMainIsAhead() {
        val release = GitHubRelease(revision, digest, 282)
        assertEquals(release, parse())
        assertEquals(release, parse(installed = revision, code = 282))
        val current = MainRevision(revision, other, release = release)
        assertTrue(current.current)
        assertFalse(current.available)
        assertTrue(MainRevision(other, other, release = release).available)
        assertFalse(MainRevision(other, revision, error = "unverified").available)
    }

    @Test
    fun mirrorRequiresTheSameSignatureAndCannotRollbackOrOverrideATie() {
        val key = Base64.getEncoder().encodeToString(keys.public.encoded)
        val signed = parseRelease(response, other, 281, key)!!
        assertEquals(signed, parseSignedNote(manifest, other, 281, key))
        assertNull(parseSignedNote(manifest.replace(digest, "f".repeat(64)), other, 281, key))
        assertNull(parseSignedNote(manifest, other, 283, key))
        assertNull(parseSignedNote(manifest + manifest, other, 281, key))
        assertEquals(signed, newestSigned(null, signed))
        assertEquals(signed, newestSigned(signed, null))
        assertEquals(signed, newestSigned(signed.copy(code = 281), signed))
        assertEquals(signed, newestSigned(signed, signed.copy(code = 281)))
        assertNull(newestSigned(signed, signed.copy(digest = "f".repeat(64))))
    }

    @Test
    fun invalidOrAmbiguousMetadataIsRejected() {
        for (bad in listOf(
            "", "null", response + " ".repeat(65_536), response.replace("false", "true"),
            response.replace("android-$revision", "main"), response.replace("HORUS.apk", "other.apk"),
            response.replace("uploaded", "open"), response.replace("sha256:$digest", "sha256:" + "e".repeat(64)),
            response.replace(asset, "$asset,$asset"), response.replace(manifest, "$manifest $manifest"),
            response.replace("282", "283"), response.replace(revision, other),
            response.replace(digest, "f".repeat(64)), response.replace(signature, "A".repeat(512)),
        )) assertNull(parse(bad))
        assertNull(parseRelease(response, other, 281, "invalid"))
        assertNull(parse(code = 283))
        assertNull(parse(code = 282))
        assertNull(parse(installed = revision, code = 281))
    }

    @Test
    fun releaseProgressCannotRedirectTheInstaller() {
        val run = AndroidUpdateState(id = "1".repeat(32), stage = UpdateStage.STARTING,
            revision = revision, releaseDigest = digest)
        val download = run.progress(run.progressAction, "download")
        assertEquals(UpdateStage.DOWNLOAD, download.stage)
        assertEquals(run, run.progress(run.progressAction, "source:$other"))
        assertEquals(run, run.progress(run.progressAction, "install:" + "f".repeat(64)))
        val ready = download.result(run.resultAction, -1, 0)
        assertEquals(revision, ready.cliRevision)
        assertEquals(digest, ready.digest)
        assertEquals(UpdateStage.READY, ready.stage)
        val sync = run.copy(syncOnly = true).result(run.resultAction, -1, 0)
        assertTrue(sync.digest.isEmpty())
        assertEquals(revision, sync.cliRevision)
        for (exit in listOf(70, 72, 73)) {
            val failed = download.result(run.resultAction, -1, exit)
            assertEquals(UpdateStage.FAILED, failed.stage)
            assertTrue(failed.digest.isEmpty())
            assertTrue(failed.cliRevision.isEmpty())
        }
        assertEquals(digest, download.result(run.resultAction, -1, 71).digest)
    }

    companion object {
        private val keys = KeyPairGenerator.getInstance("RSA").apply { initialize(2048) }.generateKeyPair()
    }
}
