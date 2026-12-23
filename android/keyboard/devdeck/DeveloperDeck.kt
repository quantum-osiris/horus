package org.osiris.android.keyboard.devdeck

import kotlinx.serialization.Serializable
import org.osiris.android.keyboard.decks.LiteralIdentifierGuard
import org.osiris.android.keyboard.privacy.EditorFieldMetadata
import org.osiris.android.keyboard.privacy.PrivacyInputFilter
import org.osiris.android.sdk.AcknowledgedDispatchTransitions
import org.osiris.android.sdk.CapabilityCryptoSigner
import org.osiris.android.sdk.ContractSerializer
import org.osiris.android.sdk.DispatchLifecyclePhase
import org.osiris.android.sdk.DispatchOutcome
import org.osiris.android.sdk.ExecutionAdapterType
import org.osiris.android.sdk.OsirisTaskIntent
import org.osiris.android.sdk.VerifiedRuntimeAck

@Serializable
enum class KeyboardFoldLayoutMode {
    COVER_COMPACT,
    COMPACT_SINGLE_HAND,
    SPLIT_ERGONOMIC_UNFOLDED,
    TABLETOP_HALF_OPENED,
    LANDSCAPE_FULL,
    FLOATING_WINDOW,
    ONE_HANDED_LEFT,
    ONE_HANDED_RIGHT,
    EXTERNAL_DISPLAY_COMPACT
}

/**
 * NEXUS-IME-001 Section 3: Dedicated Developer & Engineering Keyboard Profiles.
 * Profiles are explicitly user-selectable and optionally inferred from opt-in file extension hints
 * without inspecting unrestricted host application content.
 */
@Serializable
enum class NexusDeveloperProfile(
    val id: String,
    val displayLabel: String,
    val shortChip: String,
    val extensions: Set<String>
) {
    PYTHON("python", "Python", "Python", setOf("py", "pyi", "ipynb")),
    RUST("rust", "Rust", "Rust", setOf("rs", "toml")),
    TYPESCRIPT("typescript", "TypeScript", "TS", setOf("ts", "tsx", "js", "jsx", "mts")),
    BASH("bash", "Bash / POSIX", "Bash", setOf("sh", "bash", "zsh")),
    POWERSHELL("powershell", "PowerShell", "PS1", setOf("ps1", "psm1", "psd1")),
    QUANTUM("quantum", "Quantum / QASM 3", "Quantum", setOf("qasm", "qasm3")),
    DNALANG("dnalang", "dna::}{::lang", "DNA::}{::", setOf("dna", "dnalang"));

    companion object {
        fun fromExtensionOrHint(hint: String?): NexusDeveloperProfile? {
            val clean = hint?.trim()?.lowercase()?.substringAfterLast('.', missingDelimiterValue = hint.trim().lowercase())
                ?.removePrefix(".")
                ?.takeIf { it.isNotBlank() }
                ?: return null
            return entries.firstOrNull { clean in it.extensions || clean == it.id }
        }
    }
}

/**
 * NEXUS-IME-001 Section 5: Strict visual and semantic distinction between
 * literal insertion, AI suggestion, governed runtime execution, and human approval.
 */
@Serializable
enum class NexusActionCategory(
    val badge: String,
    val requiresAiConsent: Boolean,
    val requiresGovernanceGate: Boolean
) {
    INSERT(badge = "INSERT", requiresAiConsent = false, requiresGovernanceGate = false),
    SUGGEST(badge = "SUGGEST", requiresAiConsent = true, requiresGovernanceGate = false),
    EXECUTE(badge = "EXECUTE", requiresAiConsent = true, requiresGovernanceGate = true),
    APPROVE(badge = "APPROVE", requiresAiConsent = true, requiresGovernanceGate = true)
}

@Serializable
data class NexusMacroSpec(
    val id: String,
    val label: String,
    val payload: String,
    val category: NexusActionCategory = NexusActionCategory.INSERT,
    val scopedProfile: NexusDeveloperProfile? = null
)

@Serializable
data class NexusMissionStatusPill(
    val missionId: String,
    val title: String,
    val status: String,
    val pendingApprovals: Int = 0,
    val responderNode: String = "Node Alpha"
)

@Serializable
data class IntentPreviewCardState(
    val previewIntent: OsirisTaskIntent,
    val intentDigestSha256: String,
    val awaitingExplicitConfirmTap: Boolean,
    val lifecyclePhase: DispatchLifecyclePhase,
    val actionCategory: NexusActionCategory = NexusActionCategory.EXECUTE,
    val verifiedRuntimeAck: VerifiedRuntimeAck? = null,
    val lastOutputText: String? = null,
    val responderNode: String? = null,
    val modelUsed: String? = null,
    val receiptJcsSha256: String? = null,
    val errorSummary: String? = null
) {
    /**
     * Replaces unverified Boolean dispatch assumptions (Requirement 9):
     * remains FALSE after local Confirm tap and becomes TRUE ONLY when a signed
     * [VerifiedRuntimeAck] matching [intentDigestSha256] has been cryptographically verified.
     */
    val isRuntimeAcknowledged: Boolean
        get() = verifiedRuntimeAck != null &&
            lifecyclePhase in AcknowledgedDispatchTransitions.RUNTIME_ACKNOWLEDGED_PHASES
}

/**
 * Developer Deck, NEXUS-IME-001 Profile & Macro Registry, and OSIRIS Intent Preview Gate
 * (AT-IME-05, AT-IME-06, AT-IME-07, NK-001..NK-012, Req 2, Req 9).
 */
class DeveloperDeck {

    val developerSymbols: List<String> = listOf(
        "{", "}", "[", "]", "(", ")", "|", "/", "-", "_", ":", ";", "$", "\"", "'", "=", "<", ">"
    )

    var currentLayoutMode: KeyboardFoldLayoutMode = KeyboardFoldLayoutMode.COMPACT_SINGLE_HAND
        private set

    var activeProfile: NexusDeveloperProfile = NexusDeveloperProfile.PYTHON
        private set

    var functionRowExpanded: Boolean = false
        private set

    var activeMissionStatus: NexusMissionStatusPill? = null
        private set

    private var activeIntentPreview: IntentPreviewCardState? = null

    // Ephemeral in-RAM command history (NK-002 / NK-011 / NK-012): never persisted to disk or synced across devices.
    private val ephemeralCommandHistory = ArrayDeque<String>()

    private val customMacros = LinkedHashMap<String, NexusMacroSpec>()

    init {
        defaultMacros().forEach { customMacros[it.id] = it }
    }

    fun selectProfile(profile: NexusDeveloperProfile): NexusDeveloperProfile {
        activeProfile = profile
        return activeProfile
    }

    /**
     * Opt-in context hint only (e.g., open editor tab filename `syntax_validator.py` or `adaptive_qec.dna`).
     * Never inspects password fields or arbitrary third-party screen trees.
     */
    fun applySafeContextFileHint(fileNameOrExt: String?, fieldMetadata: EditorFieldMetadata): NexusDeveloperProfile {
        val assessment = PrivacyInputFilter.evaluateField(fieldMetadata)
        if (assessment.isRedactedSensitiveField) return activeProfile
        val inferred = NexusDeveloperProfile.fromExtensionOrHint(fileNameOrExt) ?: return activeProfile
        activeProfile = inferred
        return activeProfile
    }

    fun toggleFunctionRow(force: Boolean? = null): Boolean {
        functionRowExpanded = force ?: !functionRowExpanded
        return functionRowExpanded
    }

    fun registerMacro(spec: NexusMacroSpec) {
        require(spec.id.isNotBlank() && spec.label.isNotBlank()) { "Macro id and label must be non-blank." }
        require(!LiteralIdentifierGuard.containsTrailingSubmissionNewline(spec.payload)) {
            "NEXUS macro '${spec.id}' must not end with an auto-submitting newline."
        }
        customMacros[spec.id] = spec
    }

    fun removeMacro(id: String): Boolean = customMacros.remove(id) != null

    fun macrosForActiveProfile(): List<NexusMacroSpec> =
        customMacros.values.filter { it.scopedProfile == null || it.scopedProfile == activeProfile }

    fun getMacro(id: String): NexusMacroSpec? = customMacros[id]

    fun recordEphemeralCommandHistory(command: String, fieldMetadata: EditorFieldMetadata) {
        val assessment = PrivacyInputFilter.evaluateField(fieldMetadata)
        if (assessment.isRedactedSensitiveField) return
        val clean = LiteralIdentifierGuard.sanitizeNoAutoNewline(command).trim()
        if (clean.isEmpty()) return
        ephemeralCommandHistory.remove(clean)
        ephemeralCommandHistory.addFirst(clean)
        while (ephemeralCommandHistory.size > MAX_EPHEMERAL_HISTORY) {
            ephemeralCommandHistory.removeLast()
        }
    }

    fun recentCommandHistory(): List<String> = ephemeralCommandHistory.toList()

    fun updateMissionStatus(status: NexusMissionStatusPill?) {
        activeMissionStatus = status
    }

    /**
     * Wipes staged AI/intent previews and ephemeral command history immediately upon entering
     * a password, PIN, OTP, incognito, or `TYPE_NULL` sensitive input context (`NK-012`).
     */
    fun clearSensitiveSessionState() {
        dismissPreview()
        ephemeralCommandHistory.clear()
    }

    fun updatePosture(
        isInnerDisplayUnfolded: Boolean,
        screenWidthDp: Int,
        isHalfOpenedTabletop: Boolean = false,
        isLandscape: Boolean = false,
        isFloating: Boolean = false,
        oneHandedSide: String? = null,
        isExternalDisplay: Boolean = false
    ): KeyboardFoldLayoutMode {
        currentLayoutMode = when {
            isExternalDisplay -> KeyboardFoldLayoutMode.EXTERNAL_DISPLAY_COMPACT
            isFloating -> KeyboardFoldLayoutMode.FLOATING_WINDOW
            oneHandedSide == "LEFT" -> KeyboardFoldLayoutMode.ONE_HANDED_LEFT
            oneHandedSide == "RIGHT" -> KeyboardFoldLayoutMode.ONE_HANDED_RIGHT
            isHalfOpenedTabletop -> KeyboardFoldLayoutMode.TABLETOP_HALF_OPENED
            isInnerDisplayUnfolded || screenWidthDp >= 600 -> KeyboardFoldLayoutMode.SPLIT_ERGONOMIC_UNFOLDED
            isLandscape -> KeyboardFoldLayoutMode.LANDSCAPE_FULL
            else -> KeyboardFoldLayoutMode.COMPACT_SINGLE_HAND
        }
        return currentLayoutMode
    }

    /**
     * Step 1 of AT-IME-06 / NK-009..NK-012: User explicitly taps a governed action (`EXECUTE` / `APPROVE` / `SUGGEST`).
     * Builds a validated OsirisTaskIntent and opens the non-executing Preview Card.
     */
    fun openIntentPreview(
        draftText: String,
        fieldMetadata: EditorFieldMetadata,
        explicitUserTap: Boolean,
        taskId: String = "task-ime-${System.currentTimeMillis()}",
        adapterTarget: ExecutionAdapterType = ExecutionAdapterType.LOCAL_TERMUX,
        actionCategory: NexusActionCategory = NexusActionCategory.EXECUTE
    ): IntentPreviewCardState {
        PrivacyInputFilter.assertIntentConversionPermitted(fieldMetadata, explicitUserTap)
        val intent = OsirisTaskIntent(
            schemaVersion = "1.0",
            taskId = taskId,
            createdAtEpochMs = System.currentTimeMillis(),
            title = draftText.lineSequence().firstOrNull()?.take(60)?.ifBlank { "IME Task" } ?: "IME Task",
            promptBody = draftText,
            adapterTarget = adapterTarget,
            requestedCapabilities = listOf("exec:python3")
        )
        ContractSerializer.validateTaskIntent(intent)
        val digest = CapabilityCryptoSigner.sha256Hex(ContractSerializer.encodeTaskIntent(intent))
        val preview = IntentPreviewCardState(
            previewIntent = intent,
            intentDigestSha256 = digest,
            awaitingExplicitConfirmTap = true,
            lifecyclePhase = DispatchLifecyclePhase.PREVIEW_STAGED,
            actionCategory = actionCategory,
            verifiedRuntimeAck = null
        )
        activeIntentPreview = preview
        return preview
    }

    /**
     * Step 2 of AT-IME-06: User taps explicit Confirm on the Preview Card.
     * Moves state to CONFIRMED_AWAITING_DISPATCH — NEVER claims runtime acknowledgement yet!
     */
    fun confirmIntentPreview(): IntentPreviewCardState {
        val current = activeIntentPreview
            ?: throw IllegalStateException("No active OSIRIS Intent Preview to confirm")
        AcknowledgedDispatchTransitions.requireTransition(
            current.lifecyclePhase,
            DispatchLifecyclePhase.CONFIRMED_AWAITING_DISPATCH
        )
        val confirmed = current.copy(
            awaitingExplicitConfirmTap = false,
            lifecyclePhase = DispatchLifecyclePhase.CONFIRMED_AWAITING_DISPATCH
        )
        activeIntentPreview = confirmed
        return confirmed
    }

    fun markDispatchInFlight(): IntentPreviewCardState {
        val current = activeIntentPreview
            ?: throw IllegalStateException("No active OSIRIS Intent Preview")
        AcknowledgedDispatchTransitions.requireTransition(
            current.lifecyclePhase,
            DispatchLifecyclePhase.DISPATCHING
        )
        val updated = current.copy(lifecyclePhase = DispatchLifecyclePhase.DISPATCHING)
        activeIntentPreview = updated
        return updated
    }

    fun markOfflineQueued(): IntentPreviewCardState {
        val current = activeIntentPreview
            ?: throw IllegalStateException("No active OSIRIS Intent Preview")
        AcknowledgedDispatchTransitions.requireTransition(
            current.lifecyclePhase,
            DispatchLifecyclePhase.QUEUED_OFFLINE
        )
        val updated = current.copy(lifecyclePhase = DispatchLifecyclePhase.QUEUED_OFFLINE)
        activeIntentPreview = updated
        return updated
    }

    /**
     * Step 3 (Req 9): Cryptographically verifies the runtime acknowledgement receipt
     * before transitioning to ACKED_BY_RUNTIME.
     */
    fun recordVerifiedRuntimeAck(ack: VerifiedRuntimeAck, hmacKey: ByteArray): IntentPreviewCardState {
        val current = activeIntentPreview
            ?: throw IllegalStateException("No active OSIRIS Intent Preview")
        AcknowledgedDispatchTransitions.requireTransition(
            current.lifecyclePhase,
            DispatchLifecyclePhase.ACKED_BY_RUNTIME
        )
        AcknowledgedDispatchTransitions.verifyRuntimeAck(
            ack = ack,
            expectedTaskId = current.previewIntent.taskId,
            expectedIntentDigestSha256 = current.intentDigestSha256,
            hmacKey = hmacKey
        )
        val acked = current.copy(
            lifecyclePhase = DispatchLifecyclePhase.ACKED_BY_RUNTIME,
            verifiedRuntimeAck = ack
        )
        activeIntentPreview = acked
        return acked
    }

    fun transitionPhase(nextPhase: DispatchLifecyclePhase): IntentPreviewCardState {
        val current = activeIntentPreview
            ?: throw IllegalStateException("No active OSIRIS Intent Preview")
        AcknowledgedDispatchTransitions.requireTransition(current.lifecyclePhase, nextPhase)
        val updated = current.copy(lifecyclePhase = nextPhase)
        activeIntentPreview = updated
        return updated
    }

    /**
     * Applies a completed [DispatchOutcome] from [ImeRuntimeGateway] strictly through
     * verified [AcknowledgedDispatchTransitions] states.
     */
    fun applyDispatchOutcome(outcome: DispatchOutcome, hmacKey: ByteArray): IntentPreviewCardState {
        var cur = activeIntentPreview
            ?: throw IllegalStateException("No active OSIRIS Intent Preview")
        if (cur.lifecyclePhase == DispatchLifecyclePhase.CONFIRMED_AWAITING_DISPATCH) {
            cur = markDispatchInFlight()
        }
        if (outcome.queuedOffline) {
            val queued = markOfflineQueued().copy(errorSummary = outcome.errorSummary)
            activeIntentPreview = queued
            return queued
        }
        val ack = outcome.verifiedAck
        if (ack != null) {
            cur = recordVerifiedRuntimeAck(ack, hmacKey)
            if (outcome.ok) {
                cur = transitionPhase(DispatchLifecyclePhase.RUNNING)
                cur = transitionPhase(DispatchLifecyclePhase.EVALUATING)
                cur = transitionPhase(DispatchLifecyclePhase.COMPLETED_VERIFIED).copy(
                    lastOutputText = outcome.outputText,
                    responderNode = outcome.responderNode,
                    modelUsed = outcome.modelUsed,
                    receiptJcsSha256 = outcome.receiptJcsSha256,
                    errorSummary = null
                )
            } else {
                cur = transitionPhase(DispatchLifecyclePhase.FAILED_ATTESTED).copy(
                    lastOutputText = outcome.outputText.ifBlank { null },
                    responderNode = outcome.responderNode,
                    modelUsed = outcome.modelUsed,
                    errorSummary = outcome.errorSummary ?: "Execution failed"
                )
            }
            activeIntentPreview = cur
            return cur
        }
        val failed = transitionPhase(DispatchLifecyclePhase.FAILED_ATTESTED).copy(
            errorSummary = outcome.errorSummary ?: "Unacknowledged transport failure"
        )
        activeIntentPreview = failed
        return failed
    }

    fun dismissPreview(): IntentPreviewCardState? {
        val current = activeIntentPreview ?: return null
        val cancelled = current.copy(
            awaitingExplicitConfirmTap = false,
            lifecyclePhase = DispatchLifecyclePhase.CANCELLED
        )
        activeIntentPreview = null
        return cancelled
    }

    fun getActivePreview(): IntentPreviewCardState? = activeIntentPreview

    companion object {
        private const val MAX_EPHEMERAL_HISTORY = 20

        fun defaultMacros(): List<NexusMacroSpec> = listOf(
            NexusMacroSpec(
                id = "py_def_typed",
                label = "def fn() ->",
                payload = "def validate(payload: str) -> bool:",
                category = NexusActionCategory.INSERT,
                scopedProfile = NexusDeveloperProfile.PYTHON
            ),
            NexusMacroSpec(
                id = "rs_result_match",
                label = "Result<T,E>",
                payload = "Result<VerifiedReceipt, HorusError>",
                category = NexusActionCategory.INSERT,
                scopedProfile = NexusDeveloperProfile.RUST
            ),
            NexusMacroSpec(
                id = "ts_async_fn",
                label = "async =>",
                payload = "async (req: MissionRequest): Promise<Verdict> => ",
                category = NexusActionCategory.INSERT,
                scopedProfile = NexusDeveloperProfile.TYPESCRIPT
            ),
            NexusMacroSpec(
                id = "sh_horus_status",
                label = "horus status",
                payload = "horus status --json",
                category = NexusActionCategory.INSERT,
                scopedProfile = NexusDeveloperProfile.BASH
            ),
            NexusMacroSpec(
                id = "ps_strict",
                label = "StrictMode",
                payload = "Set-StrictMode -Version Latest; \$ErrorActionPreference = 'Stop'",
                category = NexusActionCategory.INSERT,
                scopedProfile = NexusDeveloperProfile.POWERSHELL
            ),
            NexusMacroSpec(
                id = "qasm_bell",
                label = "Bell Φ+",
                payload = "h q[0]; cx q[0], q[1];",
                category = NexusActionCategory.INSERT,
                scopedProfile = NexusDeveloperProfile.QUANTUM
            ),
            NexusMacroSpec(
                id = "dna_zcheck",
                label = "gene zcheck",
                payload = "gene zcheck() on d, a { helix a; cz d, a; helix a; }",
                category = NexusActionCategory.INSERT,
                scopedProfile = NexusDeveloperProfile.DNALANG
            ),
            NexusMacroSpec(
                id = "horus_verify_stage",
                label = "⚡ Verify Mission",
                payload = "/verify --current-mission",
                category = NexusActionCategory.EXECUTE,
                scopedProfile = null
            ),
            NexusMacroSpec(
                id = "horus_approve_stage",
                label = "✓ Approve Gate",
                payload = "/approve --verified-evidence",
                category = NexusActionCategory.APPROVE,
                scopedProfile = null
            )
        )
    }
}
