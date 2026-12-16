package org.osiris.android.keyboard.devdeck

import kotlinx.serialization.Serializable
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

@Serializable
data class IntentPreviewCardState(
    val previewIntent: OsirisTaskIntent,
    val intentDigestSha256: String,
    val awaitingExplicitConfirmTap: Boolean,
    val lifecyclePhase: DispatchLifecyclePhase,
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
 * Developer Deck & OSIRIS Intent Preview Gate (AT-IME-05, AT-IME-06, AT-IME-07, Req 2, Req 9).
 */
class DeveloperDeck {

    val developerSymbols: List<String> = listOf(
        "{", "}", "[", "]", "(", ")", "|", "/", "-", "_", ":", ";", "$", "\"", "'", "=", "<", ">"
    )

    var currentLayoutMode: KeyboardFoldLayoutMode = KeyboardFoldLayoutMode.COMPACT_SINGLE_HAND
        private set

    private var activeIntentPreview: IntentPreviewCardState? = null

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
     * Step 1 of AT-IME-06: User explicitly taps "Stage OSIRIS Intent".
     * Builds a validated OsirisTaskIntent and opens the non-executing Preview Card.
     */
    fun openIntentPreview(
        draftText: String,
        fieldMetadata: EditorFieldMetadata,
        explicitUserTap: Boolean,
        taskId: String = "task-ime-${System.currentTimeMillis()}",
        adapterTarget: ExecutionAdapterType = ExecutionAdapterType.LOCAL_TERMUX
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
}
