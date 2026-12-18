package org.osiris.android.sdk

import kotlinx.serialization.Serializable

/**
 * Canonical four-class OSIRIS execution provenance labels (Hard Invariant I7 & NEXUS Invariant 5).
 * Simulators, offline APIs, and mobile edge models NEVER emit `hardware = true` or `PHYSICAL_QPU`.
 */
@Serializable
enum class ExecutionClassLabel {
    EDGE_MOBILE,
    CLASSICAL_SIMULATOR,
    HARDWARE_EMULATOR,
    PHYSICAL_QPU
}

@Serializable
enum class BrokerSurfaceTrust {
    SOVEREIGN_LOCAL,
    UNTRUSTED_EXTERNAL
}

@Serializable
enum class BrokerGapDisposition {
    READY,
    NEEDS_CLARIFICATION,
    NEEDS_CONTEXT,
    NEEDS_POLICY,
    WAITING_APPROVAL,
    BLOCKED
}

@Serializable
enum class BrokerTierId(val displayLabel: String) {
    TIER1_AICORE_GEMINI_NANO("Tier 1 · Gemini Nano (AICore)"),
    TIER2_ALPHA_EDGE_BRIDGE_8080("Tier 2 · Edge Bridge (:8080)"),
    TIER3_BETA_PINNED_8790("Tier 3 · Node Beta (:8790)"),
    TIER4_QAL_HTTPS_OPT_IN("Tier 4 · Quantum Agent Lab (HTTPS)")
}

@Serializable
data class TierAttemptDiagnostic(
    val tier: BrokerTierId,
    val attempted: Boolean,
    val ok: Boolean,
    val model: String,
    val substrate: String,
    val executionClass: ExecutionClassLabel,
    val failureCode: String? = null,
    val failureDetail: String? = null
)

@Serializable
data class BrokerEnhanceRequest(
    val rawDraftOrPrompt: String,
    val instructionPrompt: String = "",
    val scopeWireId: String = "full_field",
    val presetWireId: String = "grounded_sys024",
    val preferBetaTunnel: Boolean = false,
    val forceAlphaOnly: Boolean = false,
    val allowUnpinnedBetaPerRequest: Boolean = false,
    val allowQalCloudPerRequest: Boolean = false,
    val isForegroundActivity: Boolean = false,
    val targetPackage: String = "org.osiris.android",
    val cursorSelection: String = "FULL_FIELD",
    val isRedactedSensitiveField: Boolean = false
)

@Serializable
data class BrokerEnhanceResult(
    val succeeded: Boolean,
    val reviewedInsertText: String,
    val answeringTier: BrokerTierId? = null,
    val modelUsed: String = "none",
    val substrateLabel: String = "none",
    val executionClass: ExecutionClassLabel = ExecutionClassLabel.EDGE_MOBILE,
    val hardware: Boolean = false,
    val droppedClaims: List<String> = emptyList(),
    val tierDiagnostics: List<TierAttemptDiagnostic> = emptyList(),
    val receiptSha256: String = "",
    val chainTipSha256: String = "",
    val actionFingerprint: String = "",
    val signerLabel: String = "SOFTWARE_ED25519",
    val warningBanner: String? = null,
    val failureSummary: String? = null
) {
    /**
     * NEXUS PR 1 ("Enhance always answers"): NEVER returns an empty string.
     * Names the answering model/substrate/executionClass on success, or the exact failing tier and reason.
     */
    fun nonEmptyStatusOrOutput(): String {
        if (succeeded && reviewedInsertText.isNotBlank()) {
            return reviewedInsertText
        }
        if (!failureSummary.isNullOrBlank()) {
            return failureSummary
        }
        val attemptedFailures = tierDiagnostics.filter { it.attempted && !it.ok }
        if (attemptedFailures.isNotEmpty()) {
            return attemptedFailures.joinToString(" | ") { d ->
                val reason = d.failureDetail?.takeIf { it.isNotBlank() } ?: d.failureCode ?: "UNAVAILABLE"
                "${d.tier.displayLabel}: $reason"
            }
        }
        return "No AI tier enabled or reachable (check Edge Bridge :8080 or Termux Ollama gemma3:1b)"
    }

    fun provenanceBadge(): String {
        val tierShort = when (answeringTier) {
            BrokerTierId.TIER1_AICORE_GEMINI_NANO -> "AICore"
            BrokerTierId.TIER2_ALPHA_EDGE_BRIDGE_8080 -> "Bridge:8080"
            BrokerTierId.TIER3_BETA_PINNED_8790 -> "Beta:8790"
            BrokerTierId.TIER4_QAL_HTTPS_OPT_IN -> "QAL:HTTPS"
            null -> substrateLabel.ifBlank { "none" }
        }
        return "$tierShort · $modelUsed · ${executionClass.name}"
    }
}

@Serializable
data class BrokerAdvanceStepSpec(
    val index: Int,
    val label: String,
    val verb: String,
    val payload: String,
    val mutatesGovernance: Boolean = false,
    val requiresHardwareQpu: Boolean = false,
    val numQubits: Int = 0
)

@Serializable
data class BrokerAdvanceStepOutcome(
    val index: Int,
    val label: String,
    val disposition: BrokerGapDisposition,
    val actionFingerprint: String,
    val eventHash: String,
    val outputText: String,
    val routedSubstrate: String
)

@Serializable
data class BrokerAdvanceResult(
    val succeeded: Boolean,
    val reviewedInsertText: String,
    val steps: List<BrokerAdvanceStepOutcome>,
    val routedSubstrateId: String = "",
    val executionClass: ExecutionClassLabel = ExecutionClassLabel.EDGE_MOBILE,
    val hardware: Boolean = false,
    val actionFingerprint: String = "",
    val receiptSha256: String = "",
    val haltReason: String? = null
)

@Serializable
data class BrokerClipLearnOutcome(
    val accepted: Boolean,
    val statusLabel: String,
    val acceptedVocabularyTerms: List<String> = emptyList(),
    val receiptSha256: String = ""
)

@Serializable
data class BrokerBellSelfTestResult(
    val ok: Boolean,
    val seed: Int = 42,
    val shots: Int = 1024,
    val count00: Int = 0,
    val count11: Int = 0,
    val outputSha256: String = "",
    val receiptSha256: String = "",
    val attestationVerified: Boolean = false,
    val executionClass: ExecutionClassLabel = ExecutionClassLabel.EDGE_MOBILE,
    val hardware: Boolean = false,
    val errorSummary: String? = null
) {
    fun formatSummaryChip(): String =
        if (ok) {
            "Bell Parity OK · seed=$seed · shots=$shots · 00:$count00 11:$count11 · sha256:${receiptSha256.take(10)} · ${executionClass.name}"
        } else {
            "Bell Self-Test FAILED: ${errorSummary ?: "bridge unreachable"}"
        }
}

@Serializable
data class QalBenchmarkCitation(
    val runId: String,
    val title: String,
    val sourceSha256: String,
    val shots: Int,
    val seed: Int = 42,
    val evidenceClass: String = ExecutionClassLabel.CLASSICAL_SIMULATOR.name,
    val createdAt: String = "",
    val publishedDispositionId: String? = null
) {
    fun formatCitationText(): String =
        "QAL run ${runId.take(8)}… · source sha256 ${sourceSha256.take(8)}… · seed $seed · $shots shots · ${evidenceClass.lowercase()}"

    /** Returns a public proof link ONLY when an owner-published disposition exists (`public_verification_proofs`). */
    fun publicProofUrlOrNull(): String? =
        publishedDispositionId?.takeIf { it.isNotBlank() }?.let { "https://www.quantumagentlab.com/verify/$it" }
}

@Serializable
data class QalSimulatorDispatchResult(
    val ok: Boolean,
    val mode: String,
    val counts: Map<String, Int> = emptyMap(),
    val receiptSha256: String = "",
    val executionClass: ExecutionClassLabel = ExecutionClassLabel.CLASSICAL_SIMULATOR,
    val hardware: Boolean = false,
    val errorCode: OsirisErrorCode? = null,
    val errorSummary: String? = null
) {
    fun formatInsertableSummary(): String {
        require(ok && errorCode == null && receiptSha256.length == 64) {
            "Refusing to format unverified simulator receipt (${errorCode ?: errorSummary})"
        }
        val topCounts = counts.entries
            .sortedByDescending { it.value }
            .take(4)
            .joinToString(", ") { "${it.key}: ${it.value}" }
        return "QAL sim ($topCounts) · receipt sha256 ${receiptSha256.take(12)}… · ${executionClass.name}"
    }
}

@Serializable
data class RouteHealthSnapshot(
    val aiCoreStatus: String = "UNPROBED",
    val aiCoreAvailable: Boolean = false,
    val edgeBridgeOnline: Boolean = false,
    val edgeBridgeModelLoaded: Boolean = false,
    val edgeBridgeModel: String = "no model",
    val edgeBridgeBackend: String = "no model",
    val edgeBridgeLedgerRows: Int = 0,
    val edgeBridgeHeadHash: String = "",
    val betaVerifiedOnline: Boolean = false,
    val betaPinnedKeyConfigured: Boolean = false,
    val betaModels: List<String> = emptyList(),
    val betaStatusReason: String = "OFF_BY_DEFAULT",
    val qalOptInEnabled: Boolean = false,
    val lastAnsweringModel: String = "none",
    val lastReceiptChainTipSha256: String = "",
    val checkedAtEpochMs: Long = 0L
)

/**
 * NEXUS Invariant 7: Bounded Auto Advance is restricted to read-only verbs until B10 + biometric grant exist.
 */
object AutoAdvancePolicyGuard {
    val ALLOWED_READ_ONLY_VERBS: Set<String> = setOf(
        "/status",
        "/ledger",
        "/diff",
        "/sync"
    )

    fun isReadOnlyVerbAllowed(verbOrPayload: String): Boolean {
        val trimmed = verbOrPayload.trim().lowercase()
        if (trimmed.isEmpty()) return false
        val head = trimmed.split(Regex("\\s+"), limit = 2).first()
        return head in ALLOWED_READ_ONLY_VERBS
    }
}

/**
 * Pure zero-network broker interface bridging `:keyboard` and system surfaces to `OsirisBrokerService` in `:app`.
 */
interface OsirisBrokerGateway : ImeRuntimeGateway {
    companion object {
        const val ACTION_BIND_BROKER = "org.osiris.android.action.BIND_OSIRIS_BROKER"
        const val PERMISSION_BIND_BROKER = "org.osiris.android.permission.BIND_OSIRIS_BROKER"
    }

    suspend fun enhance(request: BrokerEnhanceRequest): BrokerEnhanceResult

    suspend fun runBoundedAutoAdvance(
        proposedSteps: List<BrokerAdvanceStepSpec>,
        surfaceTrust: BrokerSurfaceTrust,
        preferBetaTunnel: Boolean,
        allowUnpinnedBetaPerRequest: Boolean = false,
        targetPackage: String = "org.osiris.android",
        onStepProgress: (BrokerAdvanceStepOutcome, Int) -> Unit = { _, _ -> }
    ): BrokerAdvanceResult

    fun submitExplicitClipForLearning(
        rawClipText: String,
        isExtraSensitiveFlagSet: Boolean,
        isCurrentFieldSensitive: Boolean,
        consentGranted: Boolean,
        targetPackage: String
    ): BrokerClipLearnOutcome

    suspend fun probeRouteHealth(forceBetaChallenge: Boolean = false): RouteHealthSnapshot

    suspend fun runBellParitySelfTest(): BrokerBellSelfTestResult

    suspend fun fetchRecentQalBenchmarks(orgId: String, bearerJwt: String): List<QalBenchmarkCitation>

    suspend fun runQasmOnQalSimulator(
        qasmSource: String,
        shots: Int = 1024,
        seed: Int = 42,
        explicitUserTap: Boolean,
        isRedactedSensitiveField: Boolean = false
    ): QalSimulatorDispatchResult
}
