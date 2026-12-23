package org.osiris.android.ime

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.osiris.android.ime.bridge.BetaWorkerResponse
import org.osiris.android.ime.bridge.LoopbackSubstrateDispatcher
import org.osiris.android.ime.hud.HorusTaskLifecycle
import org.osiris.android.ime.hud.HorusTaskState

/**
 * ACT-10: HORUS task lifecycle authorization boundary + ACT-09 dispatcher
 * task-execute parsing/timing.
 */
class HorusTaskLifecycleTest {

    @Test
    fun happyPath_draftToVerified() {
        var s = HorusTaskState.DRAFT
        for (next in listOf(
            HorusTaskState.AWAITING_AUTHORIZATION, HorusTaskState.QUEUED,
            HorusTaskState.ASSIGNED, HorusTaskState.EXECUTING,
            HorusTaskState.VERIFYING, HorusTaskState.VERIFIED
        )) {
            s = HorusTaskLifecycle.transition(s, next)
        }
        assertEquals(HorusTaskState.VERIFIED, s)
    }

    @Test
    fun executionRequiresExplicitAuthorization() {
        // A draft can NEVER reach QUEUED/EXECUTING without AWAITING_AUTHORIZATION
        assertFalse(HorusTaskLifecycle.canTransition(HorusTaskState.DRAFT, HorusTaskState.QUEUED))
        assertFalse(HorusTaskLifecycle.canTransition(HorusTaskState.DRAFT, HorusTaskState.EXECUTING))
        assertFalse(HorusTaskLifecycle.canTransition(HorusTaskState.AWAITING_AUTHORIZATION, HorusTaskState.EXECUTING))
        assertFalse(HorusTaskLifecycle.canTransition(HorusTaskState.QUEUED, HorusTaskState.EXECUTING))
        assertFalse(HorusTaskLifecycle.canTransition(HorusTaskState.EXECUTING, HorusTaskState.VERIFIED))
        try {
            HorusTaskLifecycle.transition(HorusTaskState.DRAFT, HorusTaskState.EXECUTING)
            fail("must throw")
        } catch (e: IllegalArgumentException) {
            assertTrue(e.message!!.contains("authorization boundary"))
        }
    }

    @Test
    fun terminalStatesAndCancellation() {
        for (s in HorusTaskState.entries) {
            if (s == HorusTaskState.VERIFIED || s == HorusTaskState.CANCELLED) {
                assertFalse(HorusTaskLifecycle.canTransition(s, HorusTaskState.CANCELLED))
            } else {
                assertTrue(HorusTaskLifecycle.canTransition(s, HorusTaskState.CANCELLED))
            }
        }
        assertFalse(HorusTaskLifecycle.canTransition(HorusTaskState.VERIFIED, HorusTaskState.EXECUTING))
        assertTrue(HorusTaskLifecycle.canTransition(HorusTaskState.EXECUTING, HorusTaskState.FAILED))
        assertTrue(HorusTaskLifecycle.canTransition(HorusTaskState.EXECUTING, HorusTaskState.BLOCKED))
    }

    @Test
    fun dispatcher_taskExecute_parsesReceiptAndTimesPhases() {
        val calls = mutableListOf<Pair<String, String>>()
        val poster = org.osiris.android.execution.FixedLengthLoopbackPoster { url, bytes, _, _ ->
            Thread.sleep(30) // simulate sign+transport
            calls += url to String(bytes, Charsets.UTF_8)
            org.osiris.android.execution.LoopbackHttpResult(
                200,
                """{"ok":true,"execution_id":"exec-beta-1","task_id":"task-1","output_text":"done","receipt_jcs_sha256":"abababababababababababababababababababababababababababababababab","responder_node":"node_beta_rtx5070ti"}"""
            )
        }
        val d = LoopbackSubstrateDispatcher(betaPoster = poster)
        val resp = kotlinx.coroutines.runBlocking {
            d.dispatchBeta8790TaskExecute("horus run --dry-run demo", fakeReceipt())
        }
        assertTrue(resp.ok)
        assertEquals("task-1", resp.task_id)
        assertEquals("ab".repeat(32), resp.receipt_jcs_sha256)
        assertTrue(calls[0].first.endsWith("/v1/cli/execute"))
        assertTrue(calls[0].second.contains("\"mode\":\"execute\""))
        val t = d.lastDispatchTiming!!
        assertTrue("sign+transport phase measured", t.signTransportMs >= 25)
        assertTrue(t.totalMs >= t.signTransportMs)
    }

    @Test
    fun dispatcher_taskExecute_failClosedOnWorkerRefusal() {
        val poster = org.osiris.android.execution.FixedLengthLoopbackPoster { _, _, _, _ ->
            org.osiris.android.execution.LoopbackHttpResult(
                422, """{"ok":false,"error":"SYS_024_REFUTED_CONSTANT:theta_lock"}"""
            )
        }
        val d = LoopbackSubstrateDispatcher(betaPoster = poster)
        val resp = kotlinx.coroutines.runBlocking {
            d.dispatchBeta8790TaskExecute("use theta_lock=51.843", fakeReceipt())
        }
        assertFalse(resp.ok)
        assertEquals("SYS_024_REFUTED_CONSTANT:theta_lock", resp.error)
    }

    private fun fakeReceipt(): org.osiris.android.ime.governance.Sys021EvidenceReceipt =
        org.osiris.android.ime.governance.Sys021EvidenceReceipt(
            prevHash = "00".repeat(32),
            eventHash = "ab".repeat(32),
            timestampNs = "1",
            monotonicNonce = "1",
            surfaceTrust = "STANDARD_APP",
            targetPackage = "org.osiris.android.test",
            cursorSelection = "0:0",
            mode = "horus_task",
            payloadSha256 = "00".repeat(32),
            signatureEd25519Hex = "cd".repeat(64),
            signerPubKeyHex = "ef".repeat(32),
            keyStorageTier = "software",
            hardwareBacked = false,
            canonicalJcsRecord = "{}"
        )
}
