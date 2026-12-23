package org.osiris.android.ime.hud

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.osiris.android.ime.bridge.BetaWorkerResponse
import org.osiris.android.ime.bridge.LoopbackSubstrateDispatcher
import org.osiris.android.ime.governance.GovernancePolicyException
import org.osiris.android.ime.governance.Sys021ReceiptLedger
import org.osiris.android.ime.privacy.SurfaceTrust

/**
 * Transport for an authorized HORUS task. Split out so the lifecycle can be
 * unit-tested without a signer or a live β:8790 worker.
 */
fun interface HorusTaskBackend {
    /** Mint the SYS-021 receipt for [draft] and submit it to the governed worker. */
    suspend fun submit(draft: String, surfaceTrust: SurfaceTrust, targetPackage: String): BetaWorkerResponse
}

/** Production backend: signed SYS-021 receipt + `/v1/cli/execute` on β:8790. */
class SignedBetaTaskBackend(
    private val dispatcher: LoopbackSubstrateDispatcher,
    private val receiptLedger: Sys021ReceiptLedger
) : HorusTaskBackend {
    override suspend fun submit(
        draft: String,
        surfaceTrust: SurfaceTrust,
        targetPackage: String
    ): BetaWorkerResponse {
        val receipt = receiptLedger.mintReceipt(
            surfaceTrust = surfaceTrust,
            targetPackage = targetPackage,
            selectionStart = 0,
            selectionEnd = 0,
            mode = "horus_task",
            sanitizedPayloadText = draft
        )
        return dispatcher.dispatchBeta8790TaskExecute(draft, receipt)
    }
}

/**
 * ACT-10: connects the keyboard HUD to the HORUS/engineering task lifecycle on
 * Node Beta via the governed, signed 8790 worker. The operator sees every
 * state (Draft → Awaiting authorization → Queued → Assigned → Executing →
 * Verifying → Verified / Failed / Blocked / Cancelled). Submitting an
 * engineering task requires an EXPLICIT authorization tap — it is never
 * implied by text insertion.
 *
 * Authorization is bound to the editor the draft came from: a tap made in a
 * different app or editor session than the draft's never submits; the draft
 * is discarded instead.
 *
 * Error paths never throw: each one settles on a legal terminal state, so a
 * cancelled or failing submission cannot crash the IME process.
 */
class HorusTaskController(
    private val scope: CoroutineScope,
    private val backend: HorusTaskBackend
) {
    constructor(
        scope: CoroutineScope,
        dispatcher: LoopbackSubstrateDispatcher,
        receiptLedger: Sys021ReceiptLedger
    ) : this(scope, SignedBetaTaskBackend(dispatcher, receiptLedger))

    companion object {
        /** Characters of the draft shown on the authorization chip. */
        const val PREVIEW_CHARS = 40

        const val DETAIL_EMPTY_DRAFT = "Select or type the task text first."
        const val DETAIL_TERMINAL_ONLY = "Tasks start only from a verified terminal app."

        /**
         * Tasks are offered only in a terminal app whose signing certificate is
         * verified (pinned), never in mail, chat or a look-alike "com.termux".
         */
        fun taskSurfaceAllowed(terminalContext: Boolean, surfaceTrust: SurfaceTrust): Boolean =
            terminalContext && (surfaceTrust == SurfaceTrust.SOVEREIGN_LOCAL ||
                surfaceTrust == SurfaceTrust.SOVEREIGN_LOCAL_TERMINAL)
        const val DETAIL_SOURCE_CHANGED =
            "Discarded: the draft came from another app or field. Start the task again."
        const val DETAIL_CANCELLED_BEFORE_SUBMIT = "Cancelled before anything was sent."
        const val DETAIL_CANCELLED_AFTER_SUBMIT =
            "Stopped waiting here. The β:8790 worker may still finish the task."

        /** One-line preview of a draft for the authorization chip. */
        fun previewOf(draft: String, maxChars: Int = PREVIEW_CHARS): String {
            val oneLine = draft.replace(Regex("\\s+"), " ").trim()
            return if (oneLine.length <= maxChars) oneLine else oneLine.take(maxChars - 1) + "…"
        }
    }

    private val _task = MutableStateFlow(HorusTaskSnapshot())
    val task: StateFlow<HorusTaskSnapshot> = _task.asStateFlow()

    private var job: Job? = null

    private fun move(
        to: HorusTaskState,
        detail: String = "",
        taskId: String? = null,
        executionId: String? = null,
        receiptSha256: String? = null
    ) {
        _task.update { cur ->
            val next = HorusTaskLifecycle.transition(cur.state, to)
            cur.copy(
                state = next, detail = detail,
                taskId = taskId ?: cur.taskId,
                executionId = executionId ?: cur.executionId,
                receiptSha256 = receiptSha256 ?: cur.receiptSha256
            )
        }
    }

    /**
     * Error path: move to [preferred] if legal, else FAILED or BLOCKED if
     * legal, else keep the current state. Never throws.
     */
    private fun settleFailure(preferred: HorusTaskState, detail: String) {
        _task.update { cur ->
            val target = listOf(preferred, HorusTaskState.FAILED, HorusTaskState.BLOCKED)
                .firstOrNull { HorusTaskLifecycle.canTransition(cur.state, it) }
            if (target != null) cur.copy(state = target, detail = detail) else cur
        }
    }

    /**
     * Draft entered → awaiting explicit authorization. Never auto-queues.
     * A blank draft stays in DRAFT with a hint instead.
     */
    fun beginTask(
        draft: String,
        sourcePackage: String = "",
        sessionId: Long = 0L,
        fromTerminal: Boolean = true
    ) {
        job?.cancel()
        if (!fromTerminal) {
            // Tasks run on β:8790 /v1/cli/execute; text from mail, chat or
            // documents must never become a task draft.
            _task.value = HorusTaskSnapshot(detail = DETAIL_TERMINAL_ONLY)
            return
        }
        val clean = draft.trim()
        if (clean.isEmpty()) {
            _task.value = HorusTaskSnapshot(detail = DETAIL_EMPTY_DRAFT)
            return
        }
        _task.value = HorusTaskSnapshot(
            state = HorusTaskLifecycle.transition(HorusTaskState.DRAFT, HorusTaskState.AWAITING_AUTHORIZATION),
            draft = clean,
            sourcePackage = sourcePackage,
            sessionId = sessionId
        )
    }

    /**
     * Explicit operator authorization: the ONLY path into QUEUED, and from
     * there the signed worker submission. Throws if the task is not awaiting
     * authorization. A tap from a different app or editor session than the
     * draft's submits nothing and discards the draft.
     */
    fun authorizeAndSubmit(
        surfaceTrust: SurfaceTrust,
        targetPackage: String,
        currentSessionId: Long = _task.value.sessionId,
        fromTerminal: Boolean = true
    ) {
        val cur = _task.value
        check(cur.state == HorusTaskState.AWAITING_AUTHORIZATION) {
            "HORUS task must be AWAITING_AUTHORIZATION to submit (was ${cur.state})"
        }
        if (!fromTerminal) {
            move(HorusTaskState.CANCELLED, detail = DETAIL_TERMINAL_ONLY)
            return
        }
        if (cur.sourcePackage != targetPackage || cur.sessionId != currentSessionId) {
            move(HorusTaskState.CANCELLED, detail = DETAIL_SOURCE_CHANGED)
            return
        }
        move(HorusTaskState.QUEUED)
        job = scope.launch {
            try {
                move(HorusTaskState.ASSIGNED, taskId = "pending")
                move(HorusTaskState.EXECUTING, detail = "submitted to β:8790")
                val resp = backend.submit(cur.draft, surfaceTrust, targetPackage)
                move(
                    HorusTaskState.VERIFYING,
                    taskId = resp.task_id, executionId = resp.execution_id,
                    detail = resp.output_text?.take(120) ?: ""
                )
                if (resp.ok && !resp.receipt_jcs_sha256.isNullOrBlank()) {
                    move(
                        HorusTaskState.VERIFIED, receiptSha256 = resp.receipt_jcs_sha256,
                        detail = "receipt ${resp.receipt_jcs_sha256.take(12)}…"
                    )
                } else {
                    settleFailure(HorusTaskState.FAILED, resp.error ?: "worker refused")
                }
            } catch (e: CancellationException) {
                // cancel() already recorded CANCELLED; never overwrite it.
                throw e
            } catch (e: GovernancePolicyException) {
                settleFailure(HorusTaskState.BLOCKED, "HTTP ${e.httpStatus}: ${e.message?.take(120)}")
            } catch (e: Throwable) {
                settleFailure(HorusTaskState.FAILED, e.message?.take(120) ?: "error")
            }
        }
    }

    /**
     * Editor or host app changed. A draft still awaiting authorization is
     * discarded so it can never be authorized from somewhere else. Tasks
     * already submitted keep reporting their state.
     */
    fun onEditorChanged() {
        if (_task.value.state == HorusTaskState.AWAITING_AUTHORIZATION) {
            move(HorusTaskState.CANCELLED, detail = DETAIL_SOURCE_CHANGED)
        }
    }

    fun cancel() {
        val wasSubmitted = _task.value.state in setOf(
            HorusTaskState.ASSIGNED, HorusTaskState.EXECUTING, HorusTaskState.VERIFYING
        )
        job?.cancel()
        val detail = if (wasSubmitted) DETAIL_CANCELLED_AFTER_SUBMIT else DETAIL_CANCELLED_BEFORE_SUBMIT
        _task.update { cur ->
            if (HorusTaskLifecycle.canTransition(cur.state, HorusTaskState.CANCELLED)) {
                cur.copy(state = HorusTaskState.CANCELLED, detail = detail)
            } else cur
        }
    }
}
