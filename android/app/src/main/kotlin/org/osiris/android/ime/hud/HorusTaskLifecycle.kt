package org.osiris.android.ime.hud

/**
 * ACT-10: operator-visible HORUS task lifecycle, wired to the governed
 * Node Beta worker (8790) — never to a raw HORUS port. Engineering task
 * execution requires an explicit authorization transition that is distinct
 * from ordinary text insertion (INSERT_REVIEWED_PROMPT).
 *
 * Pure state machine — JVM unit-testable.
 */
enum class HorusTaskState(val label: String) {
    DRAFT("Draft"),
    AWAITING_AUTHORIZATION("Awaiting authorization"),
    QUEUED("Queued"),
    ASSIGNED("Assigned"),
    EXECUTING("Executing"),
    VERIFYING("Verifying"),
    VERIFIED("Verified"),
    FAILED("Failed"),
    BLOCKED("Blocked"),
    CANCELLED("Cancelled")
}

object HorusTaskLifecycle {

    /** Legal transitions only; execution paths always require prior authorization. */
    fun canTransition(from: HorusTaskState, to: HorusTaskState): Boolean {
        if (from == to) return to == HorusTaskState.DRAFT
        return when (to) {
            HorusTaskState.DRAFT -> from == HorusTaskState.DRAFT
            HorusTaskState.AWAITING_AUTHORIZATION -> from == HorusTaskState.DRAFT
            // QUEUED is reachable ONLY from AWAITING_AUTHORIZATION: the operator
            // must explicitly authorize; a draft can never queue itself.
            HorusTaskState.QUEUED -> from == HorusTaskState.AWAITING_AUTHORIZATION
            HorusTaskState.ASSIGNED -> from == HorusTaskState.QUEUED
            // EXECUTING only after the worker accepted the task (ASSIGNED).
            HorusTaskState.EXECUTING -> from == HorusTaskState.ASSIGNED
            HorusTaskState.VERIFYING -> from == HorusTaskState.EXECUTING
            HorusTaskState.VERIFIED -> from == HorusTaskState.VERIFYING
            HorusTaskState.FAILED ->
                from == HorusTaskState.ASSIGNED || from == HorusTaskState.EXECUTING ||
                    from == HorusTaskState.VERIFYING
            HorusTaskState.BLOCKED ->
                from == HorusTaskState.QUEUED || from == HorusTaskState.ASSIGNED ||
                    from == HorusTaskState.EXECUTING
            HorusTaskState.CANCELLED -> from != HorusTaskState.VERIFIED && from != HorusTaskState.CANCELLED
        }
    }

    fun transition(from: HorusTaskState, to: HorusTaskState): HorusTaskState {
        require(canTransition(from, to)) {
            "Illegal HORUS task transition $from -> $to (authorization boundary)"
        }
        return to
    }
}

data class HorusTaskSnapshot(
    val state: HorusTaskState = HorusTaskState.DRAFT,
    val taskId: String? = null,
    val executionId: String? = null,
    val draft: String = "",
    val detail: String = "",
    val receiptSha256: String? = null,
    // Authorization binding: the app and editor session the draft was taken from.
    val sourcePackage: String = "",
    val sessionId: Long = 0L
)
