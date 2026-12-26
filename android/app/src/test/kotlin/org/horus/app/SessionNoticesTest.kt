package org.horus.app

import java.io.IOException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.sdk.HorusApiException

class SessionNoticesTest {

    private fun obj(raw: String): JsonObject = Json.parseToJsonElement(raw).jsonObject

    private fun verification(payload: String, evidenceId: String? = null): JsonObject = obj(
        """{"event_type":"verification.completed",${if (evidenceId != null) "\"evidence_id\":\"$evidenceId\"," else ""}"payload":$payload}"""
    )

    @Test
    fun `a rejected verification is red, not green`() {
        val line = transcriptLineFor(
            verification("""{"qca_verdict":"rejected","outcome":"VERIFICATION_FAILURE","verification_note":"regression test is empty"}""")
        )!!
        assertEquals(TranscriptLine.Who.VERIFY, line.who)
        assertEquals(NoticeTone.ERROR, line.tone)
        assertEquals("Verification: rejected — regression test is empty", line.text)
    }

    @Test
    fun `green needs verified success, an accepted verdict, passing checks and a receipt`() {
        val full = """{"qca_verdict":"accepted","outcome":"VERIFIED_SUCCESS","deterministic_all_passed":true,"verification_receipt_id":"rcpt_1"}"""
        assertEquals(NoticeTone.SUCCESS, verificationTone(obj(full)))

        val noReceipt = """{"qca_verdict":"accepted","outcome":"VERIFIED_SUCCESS","deterministic_all_passed":true,"verification_receipt_id":null}"""
        assertEquals(NoticeTone.ERROR, verificationTone(obj(noReceipt)))
        assertEquals(NoticeTone.SUCCESS, transcriptLineFor(verification(noReceipt, evidenceId = "rcpt_2"))!!.tone)

        val checksFailed = """{"qca_verdict":"accepted","outcome":"VERIFIED_SUCCESS","deterministic_all_passed":false,"verification_receipt_id":"rcpt_1"}"""
        assertEquals(NoticeTone.ERROR, verificationTone(obj(checksFailed)))

        val indeterminate = """{"qca_verdict":"indeterminate","outcome":"VERIFICATION_FAILURE"}"""
        assertEquals(NoticeTone.ERROR, verificationTone(obj(indeterminate)))
    }

    @Test
    fun `checks passed and pending outcomes are amber`() {
        for (outcome in listOf("INTERNAL_CHECKS_PASSED", "INDEPENDENT_VERIFICATION_PENDING")) {
            val p = obj("""{"qca_verdict":"accepted","outcome":"$outcome","deterministic_all_passed":true,"verification_receipt_id":"r"}""")
            assertEquals(outcome, NoticeTone.WARNING, verificationTone(p))
        }
    }

    @Test
    fun `a verification without a note has no trailing dash`() {
        val line = transcriptLineFor(verification("""{"qca_verdict":"indeterminate","outcome":"VERIFICATION_FAILURE"}"""))!!
        assertEquals("Verification: indeterminate", line.text)
    }

    @Test
    fun `identical consecutive errors merge into one line with a count`() {
        val busy = TranscriptLine(TranscriptLine.Who.ERROR, "Another HORUS job is working in this repository.", code = "WORKSPACE_BUSY")
        val lines = mutableListOf<TranscriptLine>()
        appendTranscriptLines(lines, listOf(busy, busy))
        appendTranscriptLines(lines, listOf(busy))
        assertEquals(1, lines.size)
        assertEquals(3, lines.single().repeats)

        val drift = TranscriptLine(TranscriptLine.Who.ERROR, "Repository changed outside this session.", code = "RECONCILE_REQUIRED", needsCheckpoint = true)
        appendTranscriptLines(lines, listOf(drift))
        assertEquals(2, lines.size)
        assertTrue(lines.last().needsCheckpoint)
    }

    @Test
    fun `errors separated by an operator message stay separate, and replies never merge`() {
        val err = TranscriptLine(TranscriptLine.Who.ERROR, "Execution failed.", code = "X")
        val you = TranscriptLine(TranscriptLine.Who.YOU, "try again")
        val reply = TranscriptLine(TranscriptLine.Who.HORUS, "Done.")
        val lines = mutableListOf<TranscriptLine>()
        appendTranscriptLines(lines, listOf(err, you, err, reply, reply))
        assertEquals(5, lines.size)
        assertTrue(lines.all { it.repeats == 1 })
    }

    @Test
    fun `same error text with a different code is not merged`() {
        val a = TranscriptLine(TranscriptLine.Who.ERROR, "Blocked.", code = "A")
        val b = TranscriptLine(TranscriptLine.Who.ERROR, "Blocked.", code = "B")
        val lines = mutableListOf<TranscriptLine>()
        appendTranscriptLines(lines, listOf(a, b))
        assertEquals(2, lines.size)
    }

    @Test
    fun `a dropped connection reads as plain words with the raw message kept as detail`() {
        val first = eventsPollNotice(IOException("connection closed"), previous = null)
        assertEquals(NoticeTone.WARNING, first.tone)
        assertEquals("Lost contact with the workstation · retrying", first.display)
        assertEquals("connection closed", first.detail)

        val second = eventsPollNotice(IOException("connection closed"), previous = first)
        val third = eventsPollNotice(IOException("connection closed"), previous = second)
        assertEquals(3, third.repeats)
        assertEquals("Lost contact with the workstation · retrying ×3", third.display)

        val other = eventsPollNotice(IOException("timeout"), previous = third)
        assertEquals(1, other.repeats)
        assertEquals("timeout", other.detail)
    }

    @Test
    fun `a refusal from HORUS is red and keeps its code`() {
        val bare = eventsPollNotice(HorusApiException(403, "HTTP_403", "HORUS returned HTTP 403"), previous = null)
        assertEquals(NoticeTone.ERROR, bare.tone)
        assertEquals("HORUS returned HTTP 403 · retrying", bare.text)
        assertEquals("HTTP 403", bare.detail)

        val busy = actionFailedNotice(
            HorusApiException(409, "WORKSPACE_BUSY", "Another HORUS job is working in this repository. Wait for it or cancel it.")
        )
        assertEquals(NoticeTone.ERROR, busy.tone)
        assertEquals("Another HORUS job is working in this repository. Wait for it or cancel it.", busy.text)
        assertEquals("WORKSPACE_BUSY · HTTP 409", busy.detail)
    }

    @Test
    fun `an action failure without a message falls back to the exception type`() {
        val n = actionFailedNotice(IllegalStateException())
        assertEquals("IllegalStateException", n.text)
        assertFalse(n.display.contains("×"))
    }
}
