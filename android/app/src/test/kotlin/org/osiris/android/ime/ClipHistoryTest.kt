package org.osiris.android.ime

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.ime.clipboard.ClipCipher
import org.osiris.android.ime.clipboard.ClipDrawerText
import org.osiris.android.ime.clipboard.ClipHistory
import org.osiris.android.ime.clipboard.ClipRow
import org.osiris.android.ime.clipboard.ClipRowStore
import org.osiris.android.ime.clipboard.ClipSecretFilter
import org.osiris.android.ime.clipboard.ClipSnippet
import org.osiris.android.ime.clipboard.PasteDetector

/** What the clip history keeps, counts, finds, skips and forgets. */
class ClipHistoryTest {

    private class Rows : ClipRowStore {
        val rows = linkedMapOf<Long, ClipRow>()
        private var next = 1L
        override fun newestFirst() = rows.values.sortedWith(compareBy({ -it.lastAtMs }, { -it.id }))
        override fun insert(lastAtMs: Long, sealed: ByteArray) =
            next++.also { rows[it] = ClipRow(it, lastAtMs, sealed) }
        override fun update(id: Long, lastAtMs: Long, sealed: ByteArray) { rows[id] = ClipRow(id, lastAtMs, sealed) }
        override fun delete(id: Long) { rows.remove(id) }
        override fun clear() = rows.clear()
    }

    private val key = ByteArray(32) { it.toByte() }
    private val rows = Rows()
    private fun open(k: ByteArray = key) = ClipHistory(rows, ClipCipher(k))

    // ---- keeping

    @Test
    fun everyCopyIsKeptAndSurvivesARestart() {
        val h = open()
        repeat(50) { h.recordCopy("copy number $it", "com.android.chrome", 1_000L + it) }
        assertEquals(50, h.all().size)
        val again = open().all()
        assertEquals(h.all(), again)
        assertEquals("copy number 49", again.first().text)
        assertEquals("com.android.chrome", again.first().app)
    }

    @Test
    fun copyingTheSameTextAgainMovesItUpAndCountsIt() {
        val h = open()
        h.recordCopy("first", "", 1)
        h.recordCopy("second", "", 2)
        h.recordCopy("first", "", 3)
        assertEquals(listOf("first", "second"), h.all().map { it.text })
        assertEquals(2, h.all().first().copies)
        assertEquals(1L, h.all().first().firstAtMs)
        assertEquals(2, rows.rows.size)
    }

    @Test
    fun aPasteIsCountedOnTheCopyWithoutMovingIt() {
        val h = open()
        h.recordCopy("older", "", 1)
        h.recordCopy("newer", "", 2)
        h.recordPaste("older", "com.whatsapp", 3)
        assertEquals(listOf("newer", "older"), open().all().map { it.text })
        assertEquals(1, open().all().last().pastes)
        assertEquals(3L, open().all().last().lastPasteAtMs)
        // Pasted before saving was turned on: kept, with no copy counted.
        h.recordPaste("a pinned snippet", "", 4)
        assertEquals(0, h.all().first().copies)
    }

    @Test
    fun theOldestGoWhenItIsFullAndBlankOrHugeTextIsNotKept() {
        val h = open()
        repeat(ClipHistory.MAX_CLIPS + 5) { h.recordCopy("n$it", "", it.toLong()) }
        assertEquals(ClipHistory.MAX_CLIPS, h.all().size)
        assertEquals(ClipHistory.MAX_CLIPS, rows.rows.size)
        assertEquals("n5", h.all().last().text)
        assertNull(h.recordCopy("  \n ", "", 9))
        assertNull(h.recordCopy("x".repeat(ClipHistory.MAX_CLIP_CHARS + 1), "", 9))
    }

    @Test
    fun deleteAndClearRemoveTheRows() {
        val h = open()
        val a = h.recordCopy("a", "", 1)!!
        h.recordCopy("b", "", 2)
        h.delete(a.id)
        assertEquals(listOf("b"), open().all().map { it.text })
        h.clear()
        assertTrue(rows.rows.isEmpty())
        assertTrue(open().all().isEmpty())
    }

    // ---- encryption

    @Test
    fun rowsHoldNoReadableTextAndNeedTheirKey() {
        val h = open()
        h.recordCopy("the launch is on Thursday", "com.linkedin.android", 1)
        h.recordCopy("the launch is on Thursday, again", "", 2)
        rows.rows.values.forEach {
            val raw = String(it.sealed, Charsets.ISO_8859_1)
            assertFalse(raw.contains("launch"))
            assertFalse(raw.contains("linkedin"))
        }
        val wrong = open(ByteArray(32) { 9 })
        assertTrue(wrong.all().isEmpty())
        assertEquals(2, wrong.unreadable)
        assertEquals("nothing was deleted", 2, rows.rows.size)
    }

    @Test
    fun aChangedRowIsRejectedAndTheSameTextNeverSealsTheSameWay() {
        val c = ClipCipher(key)
        val one = c.seal("x".toByteArray())
        val two = c.seal("x".toByteArray())
        assertFalse(one.contentEquals(two))
        assertArrayEquals("x".toByteArray(), c.open(one))
        one[one.size - 1] = (one[one.size - 1] + 1).toByte()
        assertNull(c.open(one))
        assertNull(c.open(ByteArray(3)))
    }

    // ---- finding

    @Test
    fun searchNeedsEveryWordInAnyOrder() {
        val h = open()
        h.recordCopy("git rebase origin/main", "", 1)
        h.recordCopy("Main street 5", "", 2)
        val find = { q: String -> ClipHistory.search(h.all(), q).map { it.text } }
        assertEquals(listOf("git rebase origin/main"), find("MAIN git"))
        assertEquals(2, find("main").size)
        assertEquals(2, find("  ").size)
        assertTrue(find("nope").isEmpty())
        val long = "a ".repeat(200) + "needle in here" + " b".repeat(200)
        assertTrue(ClipSnippet.around(long, "needle").contains("needle in here"))
    }

    @Test
    fun theCardSaysWhatHappenedToTheClip() {
        val h = open()
        h.recordCopy("https://example.com/a", "", 0)
        h.recordCopy("https://example.com/a", "", 0)
        val clip = h.recordPaste("https://example.com/a", "", 0)!!
        assertEquals("Link • 5 minutes ago • copied 2×, pasted 1×", ClipDrawerText.label(clip, 5 * 60_000L))
        assertTrue(ClipDrawerText.status(paused = true, count = 3).startsWith("Paused"))
    }

    // ---- secrets (all made up)

    @Test
    fun obviousSecretsAreSkipped() {
        val filler = "Ab1Cd2Ef3Gh4Ij5Kl6Mn7Op8Qr9St0Uv1Wx2"
        val secrets = listOf(
            "ghp_$filler", "github_pat_$filler", "sk-$filler", "AIza$filler", "hf_$filler", "AKIA" + "ABCDEFGH12345678",
            "-----BEGIN OPENSSH PRIVATE KEY-----\nabc",
            "EXAMPLE_API_KEY=q8w7e6r5t4y3", "{\"client_secret\": \"q8w7e6r5t4y3\"}", "Authorization: Bearer $filler",
            "password: hunterhunter", "postgres://user:pw12345@db.example.com/app",
            "https://example.com/cb?access_token=$filler",
            "123456", "123 456", "Your verification code is 482913", "G-482913 is your Google verification code",
            "4111 1111 1111 1111", "078-05-1120", filler
        )
        secrets.forEach { assertNotNull("should be skipped: $it", ClipSecretFilter.reason(it)) }
    }

    @Test
    fun ordinaryWorkIsNotMistakenForASecret() {
        listOf(
            "994ca6e5636f0ae178111b646884d3a0d84b24f9",
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            "git push -u origin feat/keyboard-context-enhance-20261228",
            "https://github.com/quantum-osiris/horus/pull/65",
            "β:8790 HTTP 403 {\"ok\": false, \"error\": \"CLIENT_KEY_UNPINNED\"}",
            "val token = refreshToken()", "max_tokens=512, num_ctx=4096", "export TOKEN=\$HORUS_WORKER_TOKEN",
            "testDebugUnitTestForClipHistoryRepository2026", "exit code 137 after 90210 ms",
            "The status code was 40310 in the auth logs", "+1 (555) 010-0199", "order 1234567890123456",
            "Meet Thursday at 10:30 in room 204"
        ).forEach { assertNull("should be kept: $it", ClipSecretFilter.reason(it)) }
    }

    // ---- pastes made from an app's own menu

    @Test
    fun aPasteIsRecognisedByCursorJumpAndText() {
        val clip = "hello world"
        assertTrue(PasteDetector.lengthMatches(3, 3, 14, 14, clip.length))
        assertTrue("replacing a selection", PasteDetector.lengthMatches(3, 9, 14, 14, clip.length))
        assertFalse("typing one letter", PasteDetector.lengthMatches(3, 3, 4, 4, clip.length))
        assertFalse("selecting", PasteDetector.lengthMatches(3, 3, 3, 14, clip.length))
        assertFalse("too short to tell", PasteDetector.lengthMatches(0, 0, 2, 2, 2))
        assertTrue(PasteDetector.textMatches("Say hello world", clip))
        assertFalse(PasteDetector.textMatches("Say something", clip))
        assertFalse(PasteDetector.textMatches(null, clip))
    }
}
