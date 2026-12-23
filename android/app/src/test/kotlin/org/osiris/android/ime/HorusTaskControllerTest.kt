package org.osiris.android.ime

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.withContext
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.ime.bridge.BetaWorkerResponse
import org.osiris.android.ime.governance.GovernancePolicyException
import org.osiris.android.ime.hud.HorusTaskBackend
import org.osiris.android.ime.hud.HorusTaskController
import org.osiris.android.ime.hud.HorusTaskState
import org.osiris.android.ime.privacy.SurfaceTrust

/**
 * HORUS task controller: authorization binding, empty drafts, and error
 * paths that must settle on a legal state instead of throwing (a throw from a
 * launched coroutine would crash the IME process on device).
 */
@OptIn(ExperimentalCoroutinesApi::class)
class HorusTaskControllerTest {

    private class FakeBackend(
        private val reply: suspend () -> BetaWorkerResponse
    ) : HorusTaskBackend {
        val submitted = mutableListOf<String>()
        override suspend fun submit(
            draft: String,
            surfaceTrust: SurfaceTrust,
            targetPackage: String
        ): BetaWorkerResponse {
            submitted += draft
            return reply()
        }
    }

    private val termux = "com.termux"
    private val trust = SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL

    @Test
    fun blankDraftNeverAwaitsAuthorization() = runTest {
        val c = HorusTaskController(this, FakeBackend { BetaWorkerResponse() })
        c.beginTask("   \n ", termux, 1)
        assertEquals(HorusTaskState.DRAFT, c.task.value.state)
        assertEquals(HorusTaskController.DETAIL_EMPTY_DRAFT, c.task.value.detail)
    }

    @Test
    fun verifiedHappyPathSubmitsTrimmedDraftOnce() = runTest {
        val backend = FakeBackend { BetaWorkerResponse(ok = true, task_id = "t1", receipt_jcs_sha256 = "a".repeat(64)) }
        val c = HorusTaskController(this, backend)
        c.beginTask("  git status  ", termux, 3)
        c.authorizeAndSubmit(trust, termux, 3)
        runCurrent()
        assertEquals(HorusTaskState.VERIFIED, c.task.value.state)
        assertEquals(listOf("git status"), backend.submitted)
    }

    @Test
    fun authorizationFromAnotherAppSubmitsNothing() = runTest {
        val backend = FakeBackend { BetaWorkerResponse(ok = true) }
        val c = HorusTaskController(this, backend)
        c.beginTask("git status", termux, 3)
        c.authorizeAndSubmit(SurfaceTrust.STANDARD_APP, "com.google.android.gm", 3)
        runCurrent()
        assertEquals(HorusTaskState.CANCELLED, c.task.value.state)
        assertEquals(HorusTaskController.DETAIL_SOURCE_CHANGED, c.task.value.detail)
        assertTrue(backend.submitted.isEmpty())
    }

    @Test
    fun authorizationFromAnotherEditorSessionSubmitsNothing() = runTest {
        val backend = FakeBackend { BetaWorkerResponse(ok = true) }
        val c = HorusTaskController(this, backend)
        c.beginTask("git status", termux, 3)
        c.authorizeAndSubmit(trust, termux, 4)
        runCurrent()
        assertEquals(HorusTaskState.CANCELLED, c.task.value.state)
        assertTrue(backend.submitted.isEmpty())
    }

    @Test
    fun editorChangeDiscardsPendingDraft() = runTest {
        val c = HorusTaskController(this, FakeBackend { BetaWorkerResponse(ok = true) })
        c.beginTask("git status", termux, 3)
        c.onEditorChanged()
        assertEquals(HorusTaskState.CANCELLED, c.task.value.state)
    }

    @Test
    fun editorChangeLeavesSubmittedTaskReporting() = runTest {
        val gate = CompletableDeferred<BetaWorkerResponse>()
        val c = HorusTaskController(this, FakeBackend { gate.await() })
        c.beginTask("git status", termux, 3)
        c.authorizeAndSubmit(trust, termux, 3)
        runCurrent()
        c.onEditorChanged()
        assertEquals(HorusTaskState.EXECUTING, c.task.value.state)
        gate.complete(BetaWorkerResponse(ok = true, receipt_jcs_sha256 = "b".repeat(64)))
        runCurrent()
        assertEquals(HorusTaskState.VERIFIED, c.task.value.state)
    }

    @Test
    fun cancelWhileWorkerIsRunningSettlesCancelledWithoutThrowing() = runTest {
        val gate = CompletableDeferred<BetaWorkerResponse>()
        val c = HorusTaskController(this, FakeBackend { gate.await() })
        c.beginTask("pytest -q", termux, 5)
        c.authorizeAndSubmit(trust, termux, 5)
        runCurrent()
        assertEquals(HorusTaskState.EXECUTING, c.task.value.state)
        c.cancel()
        runCurrent() // an exception escaping the launched job would fail runTest here
        assertEquals(HorusTaskState.CANCELLED, c.task.value.state)
        assertEquals(HorusTaskController.DETAIL_CANCELLED_AFTER_SUBMIT, c.task.value.detail)
    }

    @Test
    fun lateWorkerReplyAfterCancelDoesNotOverrideCancelled() = runTest {
        val gate = CompletableDeferred<BetaWorkerResponse>()
        // Worst case: the transport ignores cancellation and still returns a reply.
        val c = HorusTaskController(this, FakeBackend { withContext(NonCancellable) { gate.await() } })
        c.beginTask("pytest -q", termux, 5)
        c.authorizeAndSubmit(trust, termux, 5)
        runCurrent()
        c.cancel()
        gate.complete(BetaWorkerResponse(ok = true, receipt_jcs_sha256 = "c".repeat(64)))
        runCurrent()
        assertEquals(HorusTaskState.CANCELLED, c.task.value.state)
    }

    @Test
    fun transportErrorSettlesFailed() = runTest {
        val c = HorusTaskController(this, FakeBackend { throw IllegalStateException("socket closed") })
        c.beginTask("git diff", termux, 2)
        c.authorizeAndSubmit(trust, termux, 2)
        runCurrent()
        assertEquals(HorusTaskState.FAILED, c.task.value.state)
        assertEquals("socket closed", c.task.value.detail)
    }

    @Test
    fun governanceRefusalSettlesBlocked() = runTest {
        val c = HorusTaskController(this, FakeBackend { throw GovernancePolicyException(422, "firewall") })
        c.beginTask("git diff", termux, 2)
        c.authorizeAndSubmit(trust, termux, 2)
        runCurrent()
        assertEquals(HorusTaskState.BLOCKED, c.task.value.state)
        assertTrue(c.task.value.detail.startsWith("HTTP 422"))
    }

    @Test
    fun workerRefusalWithoutReceiptSettlesFailed() = runTest {
        val c = HorusTaskController(this, FakeBackend { BetaWorkerResponse(ok = false, error = "denied") })
        c.beginTask("git diff", termux, 2)
        c.authorizeAndSubmit(trust, termux, 2)
        runCurrent()
        assertEquals(HorusTaskState.FAILED, c.task.value.state)
        assertEquals("denied", c.task.value.detail)
    }

    @Test
    fun cancelBeforeSubmissionSaysNothingWasSent() = runTest {
        val backend = FakeBackend { BetaWorkerResponse(ok = true) }
        val c = HorusTaskController(this, backend)
        c.beginTask("git diff", termux, 2)
        c.cancel()
        assertEquals(HorusTaskState.CANCELLED, c.task.value.state)
        assertEquals(HorusTaskController.DETAIL_CANCELLED_BEFORE_SUBMIT, c.task.value.detail)
        assertTrue(backend.submitted.isEmpty())
    }

    @Test
    fun previewIsOneLineAndBounded() {
        assertEquals("git status", HorusTaskController.previewOf("git\n  status"))
        val long = "x".repeat(100)
        val p = HorusTaskController.previewOf(long)
        assertEquals(HorusTaskController.PREVIEW_CHARS, p.length)
        assertTrue(p.endsWith("…"))
    }
}
