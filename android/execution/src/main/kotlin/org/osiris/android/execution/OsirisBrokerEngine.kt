package org.osiris.android.execution

import org.osiris.android.execution.training.BehavioralClipTrainer
import org.osiris.android.execution.training.ClipTrainingStatus
import org.osiris.android.governance.CapabilityGovernanceEngine
import org.osiris.android.sdk.AutoAdvancePolicyGuard
import org.osiris.android.sdk.BrokerAdvanceResult
import org.osiris.android.sdk.BrokerAdvanceStepOutcome
import org.osiris.android.sdk.BrokerAdvanceStepSpec
import org.osiris.android.sdk.BrokerBellSelfTestResult
import org.osiris.android.sdk.BrokerClipLearnOutcome
import org.osiris.android.sdk.BrokerEnhanceRequest
import org.osiris.android.sdk.BrokerEnhanceResult
import org.osiris.android.sdk.BrokerGapDisposition
import org.osiris.android.sdk.BrokerSurfaceTrust
import org.osiris.android.sdk.BrokerTierId
import org.osiris.android.sdk.DispatchOutcome
import org.osiris.android.sdk.DualNodeProbeSnapshot
import org.osiris.android.sdk.ExecutionClassLabel
import org.osiris.android.sdk.OsirisBrokerGateway
import org.osiris.android.sdk.OsirisContractException
import org.osiris.android.sdk.OsirisErrorCode
import org.osiris.android.sdk.OsirisTaskIntent
import org.osiris.android.sdk.QalBenchmarkCitation
import org.osiris.android.sdk.QalSimulatorDispatchResult
import org.osiris.android.sdk.RouteHealthSnapshot
import org.osiris.android.sdk.TierAttemptDiagnostic
import java.nio.charset.StandardCharsets
import java.util.concurrent.atomic.AtomicLong

/**
 * Pluggable Tier 1 On-Device Gemini Nano (ML Kit GenAI / AICore) adapter.
 *Zero sockets; enforces `< 256` token (~1,024 chars) cap and surfaces `BACKGROUND_USE_BLOCKED`
 * cleanly when invoked from an IME window instead of a foreground Activity (`OsirisProcessTextActivity`).
 */
data class AiCoreAttemptResult(
    val available: Boolean,
    val statusLabel: String,
    val outputText: String = "",
    val modelLabel: String = "gemini-nano-aicore",
    val failureCode: String? = null,
    val failureDetail: String? = null
)

interface AiCoreGenAiAdapter {
    fun checkFeatureStatus(isForegroundActivity: Boolean): Pair<Boolean, String>
    suspend fun rewriteOrProofread(
        text: String,
        presetWireId: String,
        isForegroundActivity: Boolean
    ): AiCoreAttemptResult
}

object DefaultReflectiveAiCoreAdapter : AiCoreGenAiAdapter {
    override fun checkFeatureStatus(isForegroundActivity: Boolean): Pair<Boolean, String> {
        val rewriterPresent = runCatching {
            Class.forName("com.google.mlkit.genai.rewriting.Rewriting")
        }.isSuccess
        if (!rewriterPresent) {
            return false to "MLKIT_GENAI_SDK_NOT_BUNDLED"
        }
        return if (isForegroundActivity) {
            true to "AVAILABLE_FOREGROUND"
        } else {
            false to "VERIFY_IME_WINDOW_FOREGROUND_ON_FOLD"
        }
    }

    override suspend fun rewriteOrProofread(
        text: String,
        presetWireId: String,
        isForegroundActivity: Boolean
    ): AiCoreAttemptResult {
        val (avail, label) = checkFeatureStatus(isForegroundActivity)
        return AiCoreAttemptResult(
            available = avail,
            statusLabel = label,
            failureCode = label,
            failureDetail = "ML Kit GenAI AICore runtime not bound; routing to Tier 2 signed Edge Bridge (:8080)"
        )
    }
}

/**
 * Unified OSIRIS Broker Engine implementing the 4-tier sovereign routing waterfall:
 *   1. Tier 1: Gemini Nano via AICore (`checkFeatureStatus() == AVAILABLE` & `< 256` tokens, no sockets)
 *   2. Tier 2: Edge Bridge `:8080/v1/chat/completions` (Ed25519 request signature + attestation verify, `EDGE_MOBILE`)
 *   3. Tier 3: Node Beta `:8790/v1/enhance` (`B10` Ed25519 `/healthz?challenge=<nonce>` verified against pinned key,
 *              or single-request explicit warning override, `CLASSICAL_SIMULATOR`)
 *   4. Tier 4: `quantumagentlab.com` over HTTPS (explicit per-request opt-in, never for redacted fields)
 *
 * Appends hash-only RFC 8785 JCS receipts to `osiris_ime_receipts.jsonl` (`SOFTWARE_ED25519`)
 * and NEVER returns a silent empty response.
 */
class OsirisBrokerEngine(
    private val aiCoreAdapter: AiCoreGenAiAdapter = DefaultReflectiveAiCoreAdapter,
    private val edgeBridgeClient: EdgeBridgeSignedClient = EdgeBridgeSignedClient(),
    private val betaClient: BetaB10ChallengeClient = BetaB10ChallengeClient(),
    private val qalClient: QuantumAgentLabClient = QuantumAgentLabClient(),
    private val chainStore: ReceiptChainStore = InMemoryReceiptChainStore(),
    private val signer: WrappedEd25519Signer = HonestWrappedSoftwareEd25519Signer(),
    private val clipTrainer: BehavioralClipTrainer = BehavioralClipTrainer(chainStore = chainStore, signer = signer),
    private val legacyCliCoordinator: NexusDispatchCoordinator = NexusDispatchCoordinator(CapabilityGovernanceEngine()),
    private val pinnedBetaPubkeyProvider: () -> String = { "" }
) : OsirisBrokerGateway {

    companion object {
        const val MAX_AICORE_ESTIMATED_TOKENS = 256
    }

    private val nonceCounter = AtomicLong(chainStore.loadLastNonce())

    @Volatile
    private var lastAnsweringModel: String = "none"

    override suspend fun enhance(request: BrokerEnhanceRequest): BrokerEnhanceResult {
        if (request.isRedactedSensitiveField) {
            return BrokerEnhanceResult(
                succeeded = false,
                reviewedInsertText = "",
                failureSummary = "Blocked: sensitive/password field stays dark (NEXUS Invariant 2)"
            )
        }

        val sanitizedDraft = Rfc8785Jcs.sanitizeText(request.rawDraftOrPrompt).trim()
        val sanitizedInstr = Rfc8785Jcs.sanitizeText(request.instructionPrompt).trim()
        if (sanitizedDraft.isEmpty() && sanitizedInstr.isEmpty()) {
            return BrokerEnhanceResult(
                succeeded = false,
                reviewedInsertText = "",
                failureSummary = "Select text or enter a prompt before running OSIRIS Enhance"
            )
        }

        val (preGroundedDraft, inputDropped) = GroundingCorpusGate.filterGroundedText(
            sanitizedDraft.ifEmpty { sanitizedInstr }
        )
        if (preGroundedDraft.isEmpty()) {
            val rcpt = appendHashOnlyReceipt(
                mode = "enhance_blocked_grounding",
                targetPackage = request.targetPackage,
                cursorSelection = request.cursorSelection,
                routedSubstrate = "grounding_gate",
                executionClass = ExecutionClassLabel.EDGE_MOBILE,
                inputHashSource = sanitizedDraft,
                outputHashSource = ""
            )
            return BrokerEnhanceResult(
                succeeded = false,
                reviewedInsertText = "",
                droppedClaims = inputDropped,
                receiptSha256 = rcpt,
                chainTipSha256 = chainStore.loadTipHash(),
                failureSummary = "All sentences in selection were dropped by SYS-024 / grounding corpus (${inputDropped.size} ungrounded claim(s))"
            )
        }

        val diagnostics = mutableListOf<TierAttemptDiagnostic>()
        val directive = GroundingCorpusGate.buildEnhanceDirective(request.presetWireId, sanitizedInstr)
        val composedPrompt = "$directive\n\nDraft:\n$preGroundedDraft"
        val estimatedTokens = ((preGroundedDraft.length + 3) / 4).coerceAtLeast(1)

        // --- Tier 1: Gemini Nano through AICore (< 256 tokens, zero sockets) ---
        if (!request.preferBetaTunnel && estimatedTokens < MAX_AICORE_ESTIMATED_TOKENS &&
            request.presetWireId != "code_qasm_dna"
        ) {
            val aiRes = aiCoreAdapter.rewriteOrProofread(
                text = preGroundedDraft,
                presetWireId = request.presetWireId,
                isForegroundActivity = request.isForegroundActivity
            )
            if (aiRes.available && aiRes.outputText.isNotBlank()) {
                val (cleanOut, outDropped) = GroundingCorpusGate.filterGroundedText(aiRes.outputText)
                if (cleanOut.isNotBlank()) {
                    diagnostics += TierAttemptDiagnostic(
                        tier = BrokerTierId.TIER1_AICORE_GEMINI_NANO,
                        attempted = true,
                        ok = true,
                        model = aiRes.modelLabel,
                        substrate = "aicore_on_device",
                        executionClass = ExecutionClassLabel.EDGE_MOBILE
                    )
                    return finalizeSuccess(
                        request = request,
                        tier = BrokerTierId.TIER1_AICORE_GEMINI_NANO,
                        outputText = cleanOut,
                        modelUsed = aiRes.modelLabel,
                        substrateLabel = "aicore_on_device",
                        executionClass = ExecutionClassLabel.EDGE_MOBILE,
                        droppedClaims = (inputDropped + outDropped).distinct(),
                        diagnostics = diagnostics,
                        warningBanner = null
                    )
                }
            }
            diagnostics += TierAttemptDiagnostic(
                tier = BrokerTierId.TIER1_AICORE_GEMINI_NANO,
                attempted = true,
                ok = false,
                model = aiRes.modelLabel,
                substrate = "aicore_on_device",
                executionClass = ExecutionClassLabel.EDGE_MOBILE,
                failureCode = aiRes.failureCode ?: "AICORE_UNAVAILABLE",
                failureDetail = aiRes.failureDetail ?: aiRes.statusLabel
            )
        }

        val pinnedBetaKey = pinnedBetaPubkeyProvider().trim()
        val tryBetaFirst = request.preferBetaTunnel && !request.forceAlphaOnly &&
            (pinnedBetaKey.isNotEmpty() || request.allowUnpinnedBetaPerRequest)

        if (tryBetaFirst) {
            tryBetaTier(request, preGroundedDraft, sanitizedInstr, pinnedBetaKey, inputDropped, diagnostics)
                ?.let { return it }
        }

        // --- Tier 2: Signed Edge Bridge 127.0.0.1:8080/v1/chat/completions (NEVER raw :11434) ---
        val bridgeRes = edgeBridgeClient.sendSignedChatCompletion(
            prompt = composedPrompt,
            requestedModel = "gemma3:1b"
        )
        if (bridgeRes.ok && bridgeRes.content.isNotBlank()) {
            val (cleanOut, outDropped) = GroundingCorpusGate.filterGroundedText(bridgeRes.content)
            if (cleanOut.isNotBlank()) {
                diagnostics += TierAttemptDiagnostic(
                    tier = BrokerTierId.TIER2_ALPHA_EDGE_BRIDGE_8080,
                    attempted = true,
                    ok = true,
                    model = bridgeRes.modelUsed,
                    substrate = "edge_bridge_8080",
                    executionClass = ExecutionClassLabel.EDGE_MOBILE
                )
                return finalizeSuccess(
                    request = request,
                    tier = BrokerTierId.TIER2_ALPHA_EDGE_BRIDGE_8080,
                    outputText = cleanOut,
                    modelUsed = bridgeRes.modelUsed,
                    substrateLabel = "edge_bridge_8080",
                    executionClass = ExecutionClassLabel.EDGE_MOBILE,
                    droppedClaims = (inputDropped + outDropped).distinct(),
                    diagnostics = diagnostics,
                    warningBanner = null
                )
            }
        }
        diagnostics += TierAttemptDiagnostic(
            tier = BrokerTierId.TIER2_ALPHA_EDGE_BRIDGE_8080,
            attempted = true,
            ok = false,
            model = bridgeRes.modelUsed,
            substrate = "edge_bridge_8080",
            executionClass = ExecutionClassLabel.EDGE_MOBILE,
            failureCode = bridgeRes.failureCode ?: "EDGE_BRIDGE_FAILED",
            failureDetail = bridgeRes.failureDetail ?: "Edge Bridge (:8080) did not return verified output"
        )

        // --- Tier 3: Node Beta :8790 fallback (ONLY when B10 pinned key verifies or explicit per-request override) ---
        if (!tryBetaFirst && !request.forceAlphaOnly &&
            (pinnedBetaKey.isNotEmpty() || request.allowUnpinnedBetaPerRequest)
        ) {
            tryBetaTier(request, preGroundedDraft, sanitizedInstr, pinnedBetaKey, inputDropped, diagnostics)
                ?.let { return it }
        } else if (!request.forceAlphaOnly && pinnedBetaKey.isEmpty() && !request.allowUnpinnedBetaPerRequest) {
            diagnostics += TierAttemptDiagnostic(
                tier = BrokerTierId.TIER3_BETA_PINNED_8790,
                attempted = false,
                ok = false,
                model = "none",
                substrate = "beta_8790",
                executionClass = ExecutionClassLabel.CLASSICAL_SIMULATOR,
                failureCode = "BETA_OFF_UNTIL_PINNED",
                failureDetail = "Beta (:8790) skipped (off by default until B10 Ed25519 key is pinned)"
            )
        }

        // All enabled tiers failed -> append hash-only failure receipt & return explicit reason (NEVER silent empty!)
        val failRcpt = appendHashOnlyReceipt(
            mode = "enhance_failed_all_tiers",
            targetPackage = request.targetPackage,
            cursorSelection = request.cursorSelection,
            routedSubstrate = "none",
            executionClass = ExecutionClassLabel.EDGE_MOBILE,
            inputHashSource = preGroundedDraft,
            outputHashSource = ""
        )
        val primaryFailure = diagnostics.firstOrNull { it.attempted && it.tier == BrokerTierId.TIER2_ALPHA_EDGE_BRIDGE_8080 }
            ?: diagnostics.lastOrNull { it.attempted }
        val summary = if (primaryFailure != null) {
            "${primaryFailure.tier.displayLabel}: ${primaryFailure.failureDetail ?: primaryFailure.failureCode}"
        } else {
            "No AI tier answered (verify Edge Bridge :8080 or Termux Ollama gemma3:1b)"
        }

        return BrokerEnhanceResult(
            succeeded = false,
            reviewedInsertText = "",
            droppedClaims = inputDropped,
            tierDiagnostics = diagnostics,
            receiptSha256 = failRcpt,
            chainTipSha256 = chainStore.loadTipHash(),
            actionFingerprint = failRcpt.take(16),
            failureSummary = summary
        )
    }

    private fun tryBetaTier(
        request: BrokerEnhanceRequest,
        preGroundedDraft: String,
        sanitizedInstr: String,
        pinnedBetaKey: String,
        inputDropped: List<String>,
        diagnostics: MutableList<TierAttemptDiagnostic>
    ): BrokerEnhanceResult? {
        val betaRes = betaClient.sendGroundedEnhance(
            draft = preGroundedDraft,
            presetWireId = request.presetWireId,
            instruction = sanitizedInstr,
            pinnedPubkeyB64 = pinnedBetaKey,
            allowUnpinnedPerRequest = request.allowUnpinnedBetaPerRequest
        )
        if (betaRes.ok && betaRes.outputText.isNotBlank()) {
            val (cleanOut, outDropped) = GroundingCorpusGate.filterGroundedText(betaRes.outputText)
            if (cleanOut.isNotBlank()) {
                diagnostics += TierAttemptDiagnostic(
                    tier = BrokerTierId.TIER3_BETA_PINNED_8790,
                    attempted = true,
                    ok = true,
                    model = betaRes.modelUsed,
                    substrate = "node_beta_8790",
                    executionClass = ExecutionClassLabel.CLASSICAL_SIMULATOR
                )
                return finalizeSuccess(
                    request = request,
                    tier = BrokerTierId.TIER3_BETA_PINNED_8790,
                    outputText = cleanOut,
                    modelUsed = betaRes.modelUsed,
                    substrateLabel = "node_beta_8790",
                    executionClass = ExecutionClassLabel.CLASSICAL_SIMULATOR,
                    droppedClaims = (inputDropped + betaRes.droppedClaims + outDropped).distinct(),
                    diagnostics = diagnostics,
                    warningBanner = betaRes.warningBanner
                )
            }
        }
        diagnostics += TierAttemptDiagnostic(
            tier = BrokerTierId.TIER3_BETA_PINNED_8790,
            attempted = true,
            ok = false,
            model = betaRes.modelUsed,
            substrate = "node_beta_8790",
            executionClass = ExecutionClassLabel.CLASSICAL_SIMULATOR,
            failureCode = betaRes.failureCode ?: "BETA_ENHANCE_FAILED",
            failureDetail = betaRes.failureDetail ?: "Node Beta (:8790) did not return verified output"
        )
        return null
    }

    private fun finalizeSuccess(
        request: BrokerEnhanceRequest,
        tier: BrokerTierId,
        outputText: String,
        modelUsed: String,
        substrateLabel: String,
        executionClass: ExecutionClassLabel,
        droppedClaims: List<String>,
        diagnostics: List<TierAttemptDiagnostic>,
        warningBanner: String?
    ): BrokerEnhanceResult {
        lastAnsweringModel = modelUsed
        val receiptSha = appendHashOnlyReceipt(
            mode = "enhance_${request.presetWireId}",
            targetPackage = request.targetPackage,
            cursorSelection = request.cursorSelection,
            routedSubstrate = substrateLabel,
            executionClass = executionClass,
            inputHashSource = request.rawDraftOrPrompt,
            outputHashSource = outputText
        )
        return BrokerEnhanceResult(
            succeeded = true,
            reviewedInsertText = outputText,
            answeringTier = tier,
            modelUsed = modelUsed,
            substrateLabel = substrateLabel,
            executionClass = executionClass,
            hardware = false,
            droppedClaims = droppedClaims,
            tierDiagnostics = diagnostics,
            receiptSha256 = receiptSha,
            chainTipSha256 = chainStore.loadTipHash(),
            actionFingerprint = receiptSha.take(16),
            signerLabel = "SOFTWARE_ED25519",
            warningBanner = warningBanner
        )
    }

    override suspend fun runBoundedAutoAdvance(
        proposedSteps: List<BrokerAdvanceStepSpec>,
        surfaceTrust: BrokerSurfaceTrust,
        preferBetaTunnel: Boolean,
        allowUnpinnedBetaPerRequest: Boolean,
        targetPackage: String,
        onStepProgress: (BrokerAdvanceStepOutcome, Int) -> Unit
    ): BrokerAdvanceResult {
        if (surfaceTrust == BrokerSurfaceTrust.UNTRUSTED_EXTERNAL) {
            return BrokerAdvanceResult(
                succeeded = false,
                reviewedInsertText = "",
                steps = emptyList(),
                haltReason = "HTTP_403_UNTRUSTED_EXTERNAL_ADVANCE_FORBIDDEN"
            )
        }

        val bounded = proposedSteps.take(3)
        val outcomes = mutableListOf<BrokerAdvanceStepOutcome>()
        val outputs = mutableListOf<String>()
        var lastRcpt = ""

        for ((idx, step) in bounded.withIndex()) {
            val stepNum = idx + 1
            // NEXUS Invariant 7: reject any non-read-only verb in Auto Advance!
            if (step.mutatesGovernance || step.requiresHardwareQpu ||
                !AutoAdvancePolicyGuard.isReadOnlyVerbAllowed(step.verb)
            ) {
                val blocked = BrokerAdvanceStepOutcome(
                    index = stepNum,
                    label = step.label,
                    disposition = if (step.mutatesGovernance) BrokerGapDisposition.WAITING_APPROVAL else BrokerGapDisposition.BLOCKED,
                    actionFingerprint = "",
                    eventHash = "",
                    outputText = "",
                    routedSubstrate = "invariant7_read_only_gate"
                )
                outcomes += blocked
                onStepProgress(blocked, 120)
                return BrokerAdvanceResult(
                    succeeded = false,
                    reviewedInsertText = "",
                    steps = outcomes,
                    haltReason = "INVARIANT_7_NON_READ_ONLY_VERB_BLOCKED:${step.verb}"
                )
            }

            val health = probeRouteHealth(forceBetaChallenge = preferBetaTunnel)
            val stepSummary = when (step.verb.trim().lowercase()) {
                "/status" -> "Alpha Bridge(:8080)=${if (health.edgeBridgeOnline) health.edgeBridgeModel else "offline"} | Beta(:8790)=${if (health.betaVerifiedOnline) "VERIFIED" else health.betaStatusReason}"
                "/ledger" -> "Edge Ledger rows=${health.edgeBridgeLedgerRows} head=${health.edgeBridgeHeadHash.take(12).ifEmpty { "none" }} IME tip=${health.lastReceiptChainTipSha256.take(12)}"
                "/diff" -> "Read-only workspace summary requested via OSIRIS Broker"
                "/sync" -> "osiris.sync.v1 Beta pinned=${health.betaPinnedKeyConfigured}"
                else -> "Read-only check ${step.verb}"
            }
            outputs += stepSummary
            lastRcpt = appendHashOnlyReceipt(
                mode = "auto_advance_step_$stepNum",
                targetPackage = targetPackage,
                cursorSelection = "AUTO_ADVANCE",
                routedSubstrate = "osiris_broker_readonly",
                executionClass = ExecutionClassLabel.EDGE_MOBILE,
                inputHashSource = step.verb,
                outputHashSource = stepSummary
            )
            val outcome = BrokerAdvanceStepOutcome(
                index = stepNum,
                label = step.label,
                disposition = BrokerGapDisposition.READY,
                actionFingerprint = lastRcpt.take(16),
                eventHash = lastRcpt,
                outputText = stepSummary,
                routedSubstrate = "osiris_broker_readonly"
            )
            outcomes += outcome
            onStepProgress(outcome, 110)
        }

        val combined = outputs.joinToString(" · ")
        return BrokerAdvanceResult(
            succeeded = combined.isNotBlank(),
            reviewedInsertText = combined,
            steps = outcomes,
            routedSubstrateId = "osiris_broker_readonly",
            executionClass = ExecutionClassLabel.EDGE_MOBILE,
            hardware = false,
            actionFingerprint = lastRcpt.take(16),
            receiptSha256 = lastRcpt
        )
    }

    override fun submitExplicitClipForLearning(
        rawClipText: String,
        isExtraSensitiveFlagSet: Boolean,
        isCurrentFieldSensitive: Boolean,
        consentGranted: Boolean,
        targetPackage: String
    ): BrokerClipLearnOutcome {
        if (!consentGranted || isExtraSensitiveFlagSet || isCurrentFieldSensitive) {
            return BrokerClipLearnOutcome(
                accepted = false,
                statusLabel = "REJECTED_NO_CONSENT_OR_SENSITIVE"
            )
        }
        val res = clipTrainer.submitExplicitClipForTraining(
            rawClipText = rawClipText,
            isExtraSensitiveFlagSet = isExtraSensitiveFlagSet,
            isCurrentFieldSensitive = isCurrentFieldSensitive,
            targetPackage = targetPackage
        )
        val ok = res.status == ClipTrainingStatus.COMMITTED_LIVE ||
            res.status == ClipTrainingStatus.QUEUED_ENCRYPTED_OFFLINE
        return BrokerClipLearnOutcome(
            accepted = ok,
            statusLabel = res.status.name,
            acceptedVocabularyTerms = res.acceptedVocabularyTerms,
            receiptSha256 = chainStore.loadTipHash()
        )
    }

    override suspend fun probeRouteHealth(forceBetaChallenge: Boolean): RouteHealthSnapshot {
        val (aiAvail, aiStatus) = aiCoreAdapter.checkFeatureStatus(isForegroundActivity = false)
        val bridge = edgeBridgeClient.probeStatus()
        val pinnedKey = pinnedBetaPubkeyProvider().trim()
        val beta = if (pinnedKey.isNotEmpty() || forceBetaChallenge) {
            betaClient.probeAndVerify(pinnedKey)
        } else {
            BetaB10ChallengeClient.BetaVerificationStatus(
                httpReachable = false,
                signatureVerified = false,
                models = emptyList(),
                observedPubkeyB64 = "",
                statusReason = "OFF_BY_DEFAULT"
            )
        }
        return RouteHealthSnapshot(
            aiCoreStatus = aiStatus,
            aiCoreAvailable = aiAvail,
            edgeBridgeOnline = bridge.online,
            edgeBridgeModelLoaded = bridge.modelLoaded,
            edgeBridgeModel = bridge.activeModel,
            edgeBridgeBackend = bridge.activeBackend,
            edgeBridgeLedgerRows = bridge.ledgerRows,
            edgeBridgeHeadHash = bridge.headHash,
            betaVerifiedOnline = beta.httpReachable && beta.signatureVerified,
            betaPinnedKeyConfigured = pinnedKey.isNotEmpty(),
            betaModels = beta.models,
            betaStatusReason = beta.statusReason,
            qalOptInEnabled = false,
            lastAnsweringModel = lastAnsweringModel,
            lastReceiptChainTipSha256 = chainStore.loadTipHash(),
            checkedAtEpochMs = System.currentTimeMillis()
        )
    }

    override suspend fun runBellParitySelfTest(): BrokerBellSelfTestResult =
        edgeBridgeClient.runBellParitySelfTest()

    override suspend fun fetchRecentQalBenchmarks(orgId: String, bearerJwt: String): List<QalBenchmarkCitation> =
        qalClient.fetchBenchmarks(orgId, bearerJwt)

    override suspend fun runQasmOnQalSimulator(
        qasmSource: String,
        shots: Int,
        seed: Int,
        explicitUserTap: Boolean,
        isRedactedSensitiveField: Boolean
    ): QalSimulatorDispatchResult {
        return try {
            val res = qalClient.runQasmSimulatorAndVerifyReceipt(
                qasmSource = qasmSource,
                shots = shots,
                seed = seed,
                explicitUserTap = explicitUserTap,
                isRedactedSensitiveField = isRedactedSensitiveField
            )
            if (res.ok) {
                appendHashOnlyReceipt(
                    mode = "qal_simulator_dispatch",
                    targetPackage = "org.osiris.android",
                    cursorSelection = "QASM_SIM",
                    routedSubstrate = "quantumagentlab.com",
                    executionClass = ExecutionClassLabel.CLASSICAL_SIMULATOR,
                    inputHashSource = qasmSource,
                    outputHashSource = res.receiptSha256
                )
            }
            res
        } catch (e: OsirisContractException) {
            QalSimulatorDispatchResult(
                ok = false,
                mode = "sim",
                errorCode = e.errorCode,
                errorSummary = e.message
            )
        } catch (e: Throwable) {
            QalSimulatorDispatchResult(
                ok = false,
                mode = "sim",
                errorCode = OsirisErrorCode.ERR_REMOTE_AUTH_FAILED,
                errorSummary = e.message ?: "QAL simulator call failed"
            )
        }
    }

    override fun probeDualNodeStatus(): DualNodeProbeSnapshot {
        val bridge = edgeBridgeClient.probeStatus()
        val pinnedKey = pinnedBetaPubkeyProvider().trim()
        val beta = if (pinnedKey.isNotEmpty()) betaClient.probeAndVerify(pinnedKey) else null
        return DualNodeProbeSnapshot(
            alphaEdgeBridgeOnline = bridge.online && bridge.modelLoaded,
            alphaModelLabel = bridge.activeModel,
            betaCliWorkerOnline = beta?.signatureVerified == true,
            betaGpuModelLabel = if (beta?.signatureVerified == true) {
                beta.models.firstOrNull() ?: "qwen2.5-coder:7b"
            } else {
                "offline"
            },
            prootSandboxReady = bridge.online,
            prootSummary = if (bridge.online) "bridge_8080_ready" else "offline",
            checkedAtEpochMs = System.currentTimeMillis()
        )
    }

    override fun dispatchConfirmedIntent(
        intent: OsirisTaskIntent,
        intentDigestSha256: String,
        hmacKey: ByteArray
    ): DispatchOutcome = legacyCliCoordinator.dispatchConfirmedIntent(intent, intentDigestSha256, hmacKey)

    override fun cancelInFlight(taskId: String): Boolean = legacyCliCoordinator.cancelInFlight(taskId)

    /**
     * NEXUS Invariant 6: Every AI action appends an RFC 8785 hash-only receipt (never raw user text!)
     * signed with a software Ed25519 key labelled honestly as `SOFTWARE_ED25519` (`hardware_backed = false`).
     */
    @Synchronized
    private fun appendHashOnlyReceipt(
        mode: String,
        targetPackage: String,
        cursorSelection: String,
        routedSubstrate: String,
        executionClass: ExecutionClassLabel,
        inputHashSource: String,
        outputHashSource: String
    ): String {
        val prevHash = chainStore.loadTipHash()
        val nextNonce = nonceCounter.incrementAndGet()
        val nowNs = System.currentTimeMillis() * 1_000_000L
        val inputSha = Rfc8785Jcs.sha256Hex(inputHashSource.toByteArray(StandardCharsets.UTF_8))
        val outputSha = Rfc8785Jcs.sha256Hex(outputHashSource.toByteArray(StandardCharsets.UTF_8))

        val eventCore = mapOf(
            "cursor_selection" to cursorSelection,
            "execution_class" to executionClass.name,
            "hardware" to false,
            "input_sha256" to inputSha,
            "mode" to mode,
            "monotonic_nonce" to nextNonce.toString(),
            "output_sha256" to outputSha,
            "prev_hash" to prevHash,
            "routed_substrate" to routedSubstrate,
            "target_package" to targetPackage,
            "timestamp_ns" to nowNs.toString()
        )
        val eventHash = Rfc8785Jcs.sha256Hex(
            Rfc8785Jcs.canonicalizeMap(eventCore).toByteArray(StandardCharsets.UTF_8)
        )
        val fullCore = eventCore + mapOf(
            "event_hash" to eventHash,
            "hardware_backed" to signer.hardwareBacked,
            "key_storage_tier" to signer.keyStorageTier,
            "schema" to "osiris.ime-broker-receipt.v1",
            "signer_kind" to "SOFTWARE_ED25519"
        )
        val sigHex = signer.signUtf8(
            Rfc8785Jcs.canonicalizeMap(fullCore).toByteArray(StandardCharsets.UTF_8)
        )
        val jsonlLine = Rfc8785Jcs.canonicalizeMap(fullCore + ("ed25519_signature" to sigHex))
        chainStore.persistTip(eventHash = eventHash, monotonicNonce = nextNonce, jsonlRecord = jsonlLine)
        return eventHash
    }
}
