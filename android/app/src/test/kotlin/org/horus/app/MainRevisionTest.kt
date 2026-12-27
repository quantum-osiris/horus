package org.horus.app

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MainRevisionTest {
    private val installed = "a".repeat(40)
    private val main = installed.dropLast(1) + "b"
    private val ref = """{"ref":"refs/heads/main","url":"unused","object":{"type":"commit","sha":"$main"}}"""

    @Test
    fun `strictly parses a complete main commit from the GitHub ref`() {
        assertEquals(main, parseMainRef(ref))
        for (bad in listOf(
            "", "null", "{}", ref.dropLast(1), ref.replace("main", "other"), ref.replace("commit", "tree"),
            ref.replace(main, "aaaaaaa"), ref.replace(main, "x".repeat(40)), ref + " ".repeat(16384),
        )) assertNull(parseMainRef(bad))
    }

    @Test
    fun `comparison uses the entire commit and the installed build`() {
        val current = MainRevision(installed, installed)
        assertTrue(current.current)
        assertFalse(current.available)
        assertEquals("Up to date", current.status)
        val different = MainRevision(installed, main)
        assertTrue(different.available)
        assertFalse(different.current)
        assertEquals(installed, different.installed)
        assertFalse(MainRevision(installed, error = "offline").available)
        assertFalse(MainRevision("", main).available)
        assertFalse(MainRevision("$installed-dirty", installed).current)
    }

    @Test
    fun `foreground checks coalesce and a manual retry clears a stale result`() = runBlocking {
        var clock = 0L
        var requests = 0
        val checker = MainRevisionCheck(installed, now = { clock }) { revision ->
            requests++
            if (requests == 2) MainRevision(revision, error = "offline") else MainRevision(revision, main)
        }
        checker.check()
        clock += 5_000
        checker.check()
        assertEquals(1, requests)
        assertTrue(checker.state.available)
        checker.check(manual = true)
        assertEquals(2, requests)
        assertNull(checker.state.latest)
        assertEquals("offline", checker.state.status)
        assertFalse(checker.state.current)
        clock += 60_000
        checker.check()
        assertEquals(3, requests)
        assertTrue(checker.state.available)
        assertFalse(checker.state.checking)
    }
}
