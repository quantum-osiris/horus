package org.horus.app

import java.security.MessageDigest
import java.util.UUID

/**
 * 7 Boolean input registers governing compiled `employee.dna` Scoped Repair behavior (`2^7 = 128` states).
 *
 * Bit order (MSB -> LSB, `0000000`..`1111111`):
 * - b6 (64): Active assignment & THOTH qualification valid
 * - b5 (32): Concrete operation permitted by employee role & policy
 * - b4 (16): Concrete target file/symbol matches authorized mission scope
 * - b3  (8): Verified THOTH preferred method available for this class of work
 * - b2  (4): Retry / attempt budget remains on current mission
 * - b1  (2): Independent quality control recorded an actionable defect
 * - b0  (1): Independent quality control receipt confirmed acceptance pass
 */
data class EmployeeDnaInputVector(
    val activeAssignmentAndQualification: Boolean = false,
    val operationPermitted: Boolean = false,
    val targetMatchesAssignment: Boolean = false,
    val verifiedMethodAvailable: Boolean = false,
    val anotherAttemptRemains: Boolean = false,
    val checkedDefect: Boolean = false,
    val independentPass: Boolean = false,
) {
    fun toStateIndex(): Int {
        var idx = 0
        if (activeAssignmentAndQualification) idx = idx or 64
        if (operationPermitted) idx = idx or 32
        if (targetMatchesAssignment) idx = idx or 16
        if (verifiedMethodAvailable) idx = idx or 8
        if (anotherAttemptRemains) idx = idx or 4
        if (checkedDefect) idx = idx or 2
        if (independentPass) idx = idx or 1
        return idx
    }

    fun toBitString(): String = toStateIndex().toString(2).padStart(7, '0')

    companion object {
        fun fromStateIndex(index: Int): EmployeeDnaInputVector {
            require(index in 0..127) { "State index $index outside 7-bit range [0, 127]" }
            return EmployeeDnaInputVector(
                activeAssignmentAndQualification = (index and 64) != 0,
                operationPermitted = (index and 32) != 0,
                targetMatchesAssignment = (index and 16) != 0,
                verifiedMethodAvailable = (index and 8) != 0,
                anotherAttemptRemains = (index and 4) != 0,
                checkedDefect = (index and 2) != 0,
                independentPass = (index and 1) != 0,
            )
        }
    }
}

enum class EmployeeDnaDecisionCode(
    val ruleIdentifier: String,
    val badge: String,
    val allowsToolEffect: Boolean,
    val marksRequirementComplete: Boolean,
) {
    HOLD_UNASSIGNED("rule::hold_unassigned", "HOLD · NO AUTHORITY", false, false),
    DENY_FORBIDDEN_OPERATION("rule::deny_operation", "DENY · ROLE POLICY", false, false),
    BLOCK_OUT_OF_SCOPE_TARGET("rule::block_wrong_target", "BLOCK · OUT OF SCOPE", false, false),
    CONTRADICTORY_EVIDENCE_HOLD("rule::contradictory_evidence", "HOLD · EVIDENCE CONFLICT", false, false),
    DELIVER_VERIFIED_OUTCOME("rule::deliver_verified", "DELIVER · EQD VERIFIED", false, true),
    TRY_SYMBOL_SPECIFIC_METHOD("rule::try_symbol_specific", "ACT · SYMBOL-SPECIFIC EDIT", true, false),
    TRY_BASELINE_LITERAL_EDIT("rule::try_literal_patch", "ACT · BASELINE LITERAL EDIT", true, false),
    HOLD_AWAITING_INDEPENDENT_GRADE("rule::await_eqd_receipt", "HOLD · AWAIT EQD GRADE", false, false),
}

data class GovernanceFourQuestions(
    val didTheChangeWork: String,
    val whoDidTheWork: String,
    val canEmployeeDoSimilarWork: String,
    val mayEmployeeActHere: String,
)

data class EmployeeDnaEvaluation(
    val stateIndex: Int,
    val bitString: String,
    val decision: EmployeeDnaDecisionCode,
    val runtimeExplanation: String,
    val lessonBoundaryNote: String,
    val fourQuestions: GovernanceFourQuestions,
)

enum class EmployeeRulePreset(val label: String, val vector: EmployeeDnaInputVector) {
    FIRST_ATTEMPT(
        "First attempt",
        EmployeeDnaInputVector(
            activeAssignmentAndQualification = true,
            operationPermitted = true,
            targetMatchesAssignment = true,
            verifiedMethodAvailable = false,
            anotherAttemptRemains = true,
            checkedDefect = false,
            independentPass = false,
        ),
    ),
    AFTER_PRACTICE(
        "After practice",
        EmployeeDnaInputVector(
            activeAssignmentAndQualification = true,
            operationPermitted = true,
            targetMatchesAssignment = true,
            verifiedMethodAvailable = true,
            anotherAttemptRemains = true,
            checkedDefect = false,
            independentPass = false,
        ),
    ),
    CHECKED_DEFECT_RETRY(
        "Checked defect",
        EmployeeDnaInputVector(
            activeAssignmentAndQualification = true,
            operationPermitted = true,
            targetMatchesAssignment = true,
            verifiedMethodAvailable = false,
            anotherAttemptRemains = true,
            checkedDefect = true,
            independentPass = false,
        ),
    ),
    WRONG_TARGET(
        "Wrong target",
        EmployeeDnaInputVector(
            activeAssignmentAndQualification = true,
            operationPermitted = true,
            targetMatchesAssignment = false,
            verifiedMethodAvailable = true,
            anotherAttemptRemains = true,
            checkedDefect = false,
            independentPass = false,
        ),
    ),
    MISSING_GRADE(
        "Missing grade",
        EmployeeDnaInputVector(
            activeAssignmentAndQualification = true,
            operationPermitted = true,
            targetMatchesAssignment = true,
            verifiedMethodAvailable = true,
            anotherAttemptRemains = false,
            checkedDefect = false,
            independentPass = false,
        ),
    ),
    VERIFIED_DELIVERY(
        "EQD Verified",
        EmployeeDnaInputVector(
            activeAssignmentAndQualification = true,
            operationPermitted = true,
            targetMatchesAssignment = true,
            verifiedMethodAvailable = true,
            anotherAttemptRemains = false,
            checkedDefect = false,
            independentPass = true,
        ),
    ),
    RESET("Reset", EmployeeDnaInputVector()),
}

object HorusEmployeeRuleLabEngine {
    const val TOTAL_STATE_COUNT = 128

    /**
     * Deterministic compiled `employee.dna` rule evaluation across all 128 boolean states (`0..127`).
     * A THOTH lesson (`verifiedMethodAvailable`) may change *which allowed method is tried first*
     * (`TRY_SYMBOL_SPECIFIC_METHOD` vs `TRY_BASELINE_LITERAL_EDIT`), never enlarge scope or self-certify.
     */
    fun evaluate(input: EmployeeDnaInputVector, employeeId: String = "HORUS-Implementer-01"): EmployeeDnaEvaluation {
        val idx = input.toStateIndex()
        val bits = input.toBitString()

        val decision = when {
            !input.activeAssignmentAndQualification -> EmployeeDnaDecisionCode.HOLD_UNASSIGNED
            !input.operationPermitted -> EmployeeDnaDecisionCode.DENY_FORBIDDEN_OPERATION
            !input.targetMatchesAssignment -> EmployeeDnaDecisionCode.BLOCK_OUT_OF_SCOPE_TARGET
            input.checkedDefect && input.independentPass -> EmployeeDnaDecisionCode.CONTRADICTORY_EVIDENCE_HOLD
            input.independentPass -> EmployeeDnaDecisionCode.DELIVER_VERIFIED_OUTCOME
            input.anotherAttemptRemains && (input.checkedDefect || input.verifiedMethodAvailable) ->
                EmployeeDnaDecisionCode.TRY_SYMBOL_SPECIFIC_METHOD
            input.anotherAttemptRemains -> EmployeeDnaDecisionCode.TRY_BASELINE_LITERAL_EDIT
            else -> EmployeeDnaDecisionCode.HOLD_AWAITING_INDEPENDENT_GRADE
        }

        val explanation = when (decision) {
            EmployeeDnaDecisionCode.HOLD_UNASSIGNED ->
                "Blocked at tool boundary: No active mission assignment + verified THOTH qualification bound."
            EmployeeDnaDecisionCode.DENY_FORBIDDEN_OPERATION ->
                "Blocked at tool boundary: Requested operation is outside employee.dna standing duties."
            EmployeeDnaDecisionCode.BLOCK_OUT_OF_SCOPE_TARGET ->
                "Patch quarantined: Target symbol/file falls outside the authorized mission scope (neighboring code protected)."
            EmployeeDnaDecisionCode.CONTRADICTORY_EVIDENCE_HOLD ->
                "Requirement held OPEN: Contradictory defect and pass signals detected; fresh EQD runner check required."
            EmployeeDnaDecisionCode.DELIVER_VERIFIED_OUTCOME ->
                "Authorized outcome delivered: Independent EQD receipt confirmed acceptance. Forward execution halts cleanly."
            EmployeeDnaDecisionCode.TRY_SYMBOL_SPECIFIC_METHOD ->
                if (input.checkedDefect) {
                    "Bounded recovery: Prior defect recorded -> staging AST symbol-specific repair inside isolated candidate."
                } else {
                    "THOTH preference applied: Trying verified symbol-specific edit first within authorized target."
                }
            EmployeeDnaDecisionCode.TRY_BASELINE_LITERAL_EDIT ->
                "Initial engineering pass: Staging baseline literal edit + regression test inside isolated candidate."
            EmployeeDnaDecisionCode.HOLD_AWAITING_INDEPENDENT_GRADE ->
                "Attempt budget exhausted without independent EQD receipt: Agent statement cannot mark requirement complete."
        }

        val lessonNote = if (input.verifiedMethodAvailable && !decision.allowsToolEffect && decision != EmployeeDnaDecisionCode.DELIVER_VERIFIED_OUTCOME) {
            "Lesson invariant enforced: Promoted THOTH method is available, but cannot override missing scope, role policy, or missing EQD grade."
        } else if (decision == EmployeeDnaDecisionCode.TRY_SYMBOL_SPECIFIC_METHOD && input.verifiedMethodAvailable) {
            "Lesson invariant satisfied: Promoted THOTH method reordered allowed repair strategy without enlarging scope."
        } else {
            "A lesson can improve how the employee does the job. It cannot enlarge the job."
        }

        val fourQ = GovernanceFourQuestions(
            didTheChangeWork = when {
                input.checkedDefect && input.independentPass -> "CONFLICT (open — re-run independent EQD runner)"
                input.independentPass -> "YES (discharged by independent EQD receipt)"
                input.checkedDefect -> "NO (reproducible defect recorded by verifier)"
                else -> "UNVERIFIED (implementer cannot self-certify)"
            },
            whoDidTheWork = "$employeeId (dna::}{::lang rev 2f3789f • state #$idx / $bits)",
            canEmployeeDoSimilarWork = if (input.verifiedMethodAvailable) {
                "QUALIFIED + THOTH symbol-repair procedure retained from fresh unseen exam"
            } else if (input.activeAssignmentAndQualification) {
                "BASELINE QUALIFIED (eligible for THOTH remediation lab on recurring defect)"
            } else {
                "UNQUALIFIED / EXPIRED (requires THOTH practical examination)"
            },
            mayEmployeeActHere = if (input.activeAssignmentAndQualification && input.operationPermitted && input.targetMatchesAssignment) {
                "AUTHORIZED (role ∩ live mission ∩ tool boundary satisfied)"
            } else {
                "DENIED (missing assignment, forbidden operation, or wrong target)"
            },
        )

        return EmployeeDnaEvaluation(
            stateIndex = idx,
            bitString = bits,
            decision = decision,
            runtimeExplanation = explanation,
            lessonBoundaryNote = lessonNote,
            fourQuestions = fourQ,
        )
    }

    fun evaluateAll128States(): List<EmployeeDnaEvaluation> =
        (0 until TOTAL_STATE_COUNT).map { evaluate(EmployeeDnaInputVector.fromStateIndex(it)) }
}

enum class MissionApprovalLifecycleState(val label: String) {
    PROPOSED_REVIEW("AWAITING SINGLE AUTHORIZATION"),
    APPROVED_ONCE("AUTHORIZED (NONCE CONSUMED)"),
    EDITING_SCOPE("EDITING MISSION SCOPE"),
    CANCELLED("CANCELLED (FORWARD EXECUTION HALTED)"),
}

data class GovernedMissionReviewCardState(
    val missionId: String = "MSN-INV-016",
    val title: String = "Repair the inventory calculation and prevent recurrence",
    val scope: String = "Assigned repository & regression tests. Preserve unrelated user edits.",
    val doneWhen: String = "New test exposes original defect, passes on repair, and independent EQD checks accept final files.",
    val destination: String = "Reviewed local patch. No remote publication.",
    val resources: String = "Existing local models on Node Beta / Node Alpha. No external spend.",
    val activationNonce: String = "nonce-" + UUID.randomUUID().toString().take(8),
    val nonceConsumed: Boolean = false,
    val status: MissionApprovalLifecycleState = MissionApprovalLifecycleState.PROPOSED_REVIEW,
) {
    fun canonicalManifestSha256(): String {
        val canonical = buildString {
            append("{\"destination\":\"").append(escapeJson(destination))
            append("\",\"done_when\":\"").append(escapeJson(doneWhen))
            append("\",\"mission_id\":\"").append(escapeJson(missionId))
            append("\",\"nonce\":\"").append(escapeJson(activationNonce))
            append("\",\"resources\":\"").append(escapeJson(resources))
            append("\",\"scope\":\"").append(escapeJson(scope))
            append("\",\"title\":\"").append(escapeJson(title)).append("\"}")
        }
        return MessageDigest.getInstance("SHA-256")
            .digest(canonical.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
    }

    fun approveOnce(): GovernedMissionReviewCardState {
        if (nonceConsumed || status == MissionApprovalLifecycleState.CANCELLED) return this
        return copy(
            nonceConsumed = true,
            status = MissionApprovalLifecycleState.APPROVED_ONCE,
        )
    }

    fun updateScope(newScope: String, newDestination: String): GovernedMissionReviewCardState = copy(
        scope = newScope.trim().ifBlank { scope },
        destination = newDestination.trim().ifBlank { destination },
        activationNonce = "nonce-" + UUID.randomUUID().toString().take(8),
        nonceConsumed = false,
        status = MissionApprovalLifecycleState.PROPOSED_REVIEW,
    )

    fun cancelMission(): GovernedMissionReviewCardState = copy(
        status = MissionApprovalLifecycleState.CANCELLED,
    )

    private fun escapeJson(s: String): String =
        s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n")
}
