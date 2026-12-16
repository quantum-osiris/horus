package org.osiris.android.sdk

import kotlinx.serialization.Serializable

/**
 * Explicit, non-Boolean dispatch lifecycle replacing `dispatchedToRuntime: Boolean` (Req 9).
 * An intent is NEVER considered acknowledged by a runtime until a cryptographically bound
 * [VerifiedRuntimeAck] is verified against the staged intent's SHA-256 digest.
 */
@Serializable
enum class DispatchLifecyclePhase {
    PREVIEW_STAGED,
    CONFIRMED_AWAITING_DISPATCH,
    DISPATCHING,
    QUEUED_OFFLINE,
    ACKED_BY_RUNTIME,
    RUNNING,
    EVALUATING,
    COMPLETED_VERIFIED,
    FAILED_ATTESTED,
    BLOCKED_POLICY,
    CANCELLED
}

@Serializable
data class VerifiedRuntimeAck(
    val executionId: String,
    val taskId: String,
    val intentDigestSha256: String,
    val runtimeNodeId: String,
    val transport: String,
    val ackTimestampEpochMs: Long,
    val signatureHex: String
) {
    fun canonicalSigningPreimage(): String =
        "$executionId|$taskId|$intentDigestSha256|$runtimeNodeId|$transport|$ackTimestampEpochMs"

    companion object {
        fun issueSignedAck(
            hmacKey: ByteArray,
            executionId: String,
            taskId: String,
            intentDigestSha256: String,
            runtimeNodeId: String,
            transport: String,
            ackTimestampEpochMs: Long
        ): VerifiedRuntimeAck {
            val preimage = "$executionId|$taskId|$intentDigestSha256|$runtimeNodeId|$transport|$ackTimestampEpochMs"
            val sig = CapabilityCryptoSigner.hmacSha256Hex(hmacKey, preimage)
            return VerifiedRuntimeAck(
                executionId = executionId,
                taskId = taskId,
                intentDigestSha256 = intentDigestSha256,
                runtimeNodeId = runtimeNodeId,
                transport = transport,
                ackTimestampEpochMs = ackTimestampEpochMs,
                signatureHex = sig
            )
        }
    }
}

object AcknowledgedDispatchTransitions {

    private val ALLOWED: Map<DispatchLifecyclePhase, Set<DispatchLifecyclePhase>> = mapOf(
        DispatchLifecyclePhase.PREVIEW_STAGED to setOf(
            DispatchLifecyclePhase.CONFIRMED_AWAITING_DISPATCH,
            DispatchLifecyclePhase.BLOCKED_POLICY,
            DispatchLifecyclePhase.CANCELLED
        ),
        DispatchLifecyclePhase.CONFIRMED_AWAITING_DISPATCH to setOf(
            DispatchLifecyclePhase.DISPATCHING,
            DispatchLifecyclePhase.QUEUED_OFFLINE,
            DispatchLifecyclePhase.BLOCKED_POLICY,
            DispatchLifecyclePhase.CANCELLED
        ),
        DispatchLifecyclePhase.DISPATCHING to setOf(
            DispatchLifecyclePhase.ACKED_BY_RUNTIME,
            DispatchLifecyclePhase.QUEUED_OFFLINE,
            DispatchLifecyclePhase.FAILED_ATTESTED,
            DispatchLifecyclePhase.CANCELLED
        ),
        DispatchLifecyclePhase.QUEUED_OFFLINE to setOf(
            DispatchLifecyclePhase.DISPATCHING,
            DispatchLifecyclePhase.CANCELLED
        ),
        DispatchLifecyclePhase.ACKED_BY_RUNTIME to setOf(
            DispatchLifecyclePhase.RUNNING,
            DispatchLifecyclePhase.FAILED_ATTESTED,
            DispatchLifecyclePhase.CANCELLED
        ),
        DispatchLifecyclePhase.RUNNING to setOf(
            DispatchLifecyclePhase.EVALUATING,
            DispatchLifecyclePhase.QUEUED_OFFLINE,
            DispatchLifecyclePhase.FAILED_ATTESTED,
            DispatchLifecyclePhase.CANCELLED
        ),
        DispatchLifecyclePhase.EVALUATING to setOf(
            DispatchLifecyclePhase.COMPLETED_VERIFIED,
            DispatchLifecyclePhase.FAILED_ATTESTED,
            DispatchLifecyclePhase.CANCELLED
        ),
        DispatchLifecyclePhase.COMPLETED_VERIFIED to emptySet(),
        DispatchLifecyclePhase.FAILED_ATTESTED to emptySet(),
        DispatchLifecyclePhase.BLOCKED_POLICY to emptySet(),
        DispatchLifecyclePhase.CANCELLED to emptySet()
    )

    val RUNTIME_ACKNOWLEDGED_PHASES: Set<DispatchLifecyclePhase> = setOf(
        DispatchLifecyclePhase.ACKED_BY_RUNTIME,
        DispatchLifecyclePhase.RUNNING,
        DispatchLifecyclePhase.EVALUATING,
        DispatchLifecyclePhase.COMPLETED_VERIFIED
    )

    fun requireTransition(from: DispatchLifecyclePhase, to: DispatchLifecyclePhase) {
        val permitted = ALLOWED[from].orEmpty()
        if (to !in permitted) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_INVALID_STATE_TRANSITION,
                "Illegal dispatch lifecycle transition: $from -> $to"
            )
        }
    }

    fun verifyRuntimeAck(
        ack: VerifiedRuntimeAck,
        expectedTaskId: String,
        expectedIntentDigestSha256: String,
        hmacKey: ByteArray
    ) {
        if (ack.taskId != expectedTaskId) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_AUTH_UNAUTHORIZED,
                "Runtime ACK taskId '${ack.taskId}' does not match staged taskId '$expectedTaskId'"
            )
        }
        if (!CapabilityCryptoSigner.constantTimeEquals(ack.intentDigestSha256, expectedIntentDigestSha256)) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_EVIDENCE_TAMPERED,
                "Runtime ACK intent digest mismatch"
            )
        }
        val expectedSig = CapabilityCryptoSigner.hmacSha256Hex(hmacKey, ack.canonicalSigningPreimage())
        if (!CapabilityCryptoSigner.constantTimeEquals(expectedSig, ack.signatureHex)) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_AUTH_UNAUTHORIZED,
                "Runtime ACK cryptographic signature verification failed"
            )
        }
    }
}

/**
 * Pure contract decoupling `:keyboard` (zero outbound sockets) from `:execution` / `:runtime-bridge`.
 */
@Serializable
data class DualNodeProbeSnapshot(
    val alphaEdgeBridgeOnline: Boolean = false,
    val alphaModelLabel: String = "offline",
    val betaCliWorkerOnline: Boolean = false,
    val betaGpuModelLabel: String = "offline",
    val prootSandboxReady: Boolean = false,
    val prootSummary: String = "unprobed",
    val checkedAtEpochMs: Long = 0L
)

@Serializable
data class DispatchOutcome(
    val ok: Boolean,
    val verifiedAck: VerifiedRuntimeAck? = null,
    val outputText: String = "",
    val responderNode: String = "none",
    val modelUsed: String = "none",
    val receiptJcsSha256: String = "",
    val queuedOffline: Boolean = false,
    val errorSummary: String? = null
)

interface ImeRuntimeGateway {
    fun probeDualNodeStatus(): DualNodeProbeSnapshot
    fun dispatchConfirmedIntent(
        intent: OsirisTaskIntent,
        intentDigestSha256: String,
        hmacKey: ByteArray
    ): DispatchOutcome
    fun cancelInFlight(taskId: String): Boolean
}
