package org.osiris.android.execution.remote

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put
import org.osiris.android.bridge.termux.DualSubstrateHardwareDetector
import org.osiris.android.dnalang.DnaLangL0Validator
import org.osiris.android.dnalang.SubstrateInvariants
import org.osiris.android.evaluation.IndependentEvaluatorEngine
import org.osiris.android.evidence.DynamicEvidenceLedger
import org.osiris.android.governance.ActionTargetContext
import org.osiris.android.governance.CapabilityGovernanceEngine
import org.osiris.android.sdk.CapabilityCryptoSigner
import org.osiris.android.sdk.CapabilityGrant
import org.osiris.android.sdk.EvaluationOutcome
import org.osiris.android.sdk.EvaluationReport
import org.osiris.android.sdk.EvidenceManifest
import org.osiris.android.sdk.ExecutionAdapterType
import org.osiris.android.sdk.ExecutionMode
import org.osiris.android.sdk.OsirisContractException
import org.osiris.android.sdk.OsirisErrorCode
import org.osiris.android.sdk.OsirisTaskIntent
import org.osiris.android.sdk.TestResult
import java.nio.charset.StandardCharsets
import java.util.Base64

@Serializable
data class RemoteEndpointCredentials(
    val endpointUrl: String,
    val bearerToken: String,
    val serverCertSha256Pin: String
)

data class RemoteExecutionResult(
    val executionId: String,
    val remoteJobId: String,
    val evaluationReport: EvaluationReport,
    val evidenceManifest: EvidenceManifest,
    val artifactBytes: Map<String, ByteArray>
)

/**
 * Authenticated remote execution adapter (AT-HYB-03, AT-HYB-04, AT-HYB-05).
 *
 * This adapter performs an actual HTTPS dispatch to a remote worker and builds its evidence
 * from the worker's returned receipt. It never synthesizes a success: a missing, malformed,
 * non-2xx or digest-mismatched receipt yields a typed failure and no `TESTED_PASS`.
 *
 * Dispatch order follows OSIRIS-ANDROID-SPEC-001 section 12.2:
 *  1. authorize and atomically consume the single-use grant (before any resolver or socket work),
 *  2. persist the dispatch intent to the evidence ledger,
 *  3. dispatch through [transport],
 *  4. validate the returned receipt and artifact digests,
 *  5. record the outcome.
 *
 * A transport failure is reported as `INCONCLUSIVE`/`INDETERMINATE` semantics, so a caller can
 * reconcile rather than retry blindly; the adapter never claims the effect did not happen.
 */
class RemoteExecutionAdapter(
    private val governanceEngine: CapabilityGovernanceEngine,
    private val evaluatorEngine: IndependentEvaluatorEngine = IndependentEvaluatorEngine(),
    private val evidenceLedger: DynamicEvidenceLedger = DynamicEvidenceLedger(),
    private val transport: RemoteWorkerTransport = HttpsPinnedTransport
) {
    private val json = Json { ignoreUnknownKeys = true }

    fun executeRemoteTask(
        executionId: String,
        intent: OsirisTaskIntent,
        grant: CapabilityGrant,
        credentials: RemoteEndpointCredentials,
        workingDirectory: String = grant.allowedDirectories.firstOrNull() ?: "/workspace",
        nowEpochMs: Long = System.currentTimeMillis()
    ): RemoteExecutionResult {
        validateCredentials(credentials)

        // 1. Authorization is consumed before any network work, so a dispatch cannot outrun its grant.
        governanceEngine.authorizeAndConsumeGrant(
            grant = grant,
            context = ActionTargetContext(
                taskId = intent.taskId,
                targetDirectory = workingDirectory,
                commandExecutable = "osiris-remote-worker",
                requiresNetwork = true
            ),
            nowEpochMs = nowEpochMs
        )

        val betaProfile = DualSubstrateHardwareDetector.detectProfile(
            overrideArch = "x86_64",
            overridePrefixEnv = null
        )
        val dnaValidation = DnaLangL0Validator.validateDnaSource(
            dnaContent = "ORGANISM RemoteJob { HORIZON_SEC = ${SubstrateInvariants.NODE_BETA_HORIZON_SEC} }",
            observedCoherence = 0.0250,
            substitutionInvariantVerified = true
        )

        val idempotencyKey = CapabilityCryptoSigner.sha256Hex(
            "$executionId|${intent.taskId}|${grant.grantId}|${grant.payloadDigestOrTaskDigest(intent)}"
        )
        val payload = buildRequestPayload(
            executionId = executionId,
            intent = intent,
            grant = grant,
            genomeDigest = dnaValidation.genomeDigestSha256,
            idempotencyKey = idempotencyKey,
            nowEpochMs = nowEpochMs
        )
        val payloadBytes = payload.toString().toByteArray(StandardCharsets.UTF_8)

        // 2. Write-ahead: the intent to dispatch is durable before the socket opens.
        evidenceLedger.appendEvent(
            executionId = executionId,
            eventType = "REMOTE_DISPATCH_INTENT",
            payload = "url=${credentials.endpointUrl}|pin=${credentials.serverCertSha256Pin.lowercase()}" +
                "|payload_sha256=${CapabilityCryptoSigner.sha256Hex(String(payloadBytes, StandardCharsets.UTF_8))}" +
                "|grant=${grant.grantId}|idem=$idempotencyKey",
            timestampEpochMs = nowEpochMs
        )

        // 3. Dispatch.
        val response = transport.dispatch(
            RemoteWorkerRequest(
                url = credentials.endpointUrl,
                bearerToken = credentials.bearerToken,
                expectedCertSha256Pin = credentials.serverCertSha256Pin,
                payloadJson = payloadBytes,
                idempotencyKey = idempotencyKey,
                executionId = executionId,
                readTimeoutMs = (SubstrateInvariants.NODE_BETA_HORIZON_SEC * 1000.0).toInt()
            )
        )

        // 4. A transport that never delivered cannot be reported as a completed execution.
        if (!response.transported) {
            evidenceLedger.appendEvent(
                executionId = executionId,
                eventType = "REMOTE_DISPATCH_UNKNOWN_OUTCOME",
                payload = "error=${response.errorDetail ?: "transport failure"}|reconcile_required=true",
                timestampEpochMs = nowEpochMs
            )
            throw OsirisContractException(
                OsirisErrorCode.ERR_EXECUTION_TIMEOUT,
                "Remote dispatch outcome unknown (${response.errorDetail ?: "transport failure"}); " +
                    "effect must be reconciled, not retried blindly"
            )
        }
        if (!response.isSuccess) {
            evidenceLedger.appendEvent(
                executionId = executionId,
                eventType = "REMOTE_DISPATCH_REJECTED",
                payload = "status=${response.statusCode}",
                timestampEpochMs = nowEpochMs
            )
            val code = when (response.statusCode) {
                401, 403 -> OsirisErrorCode.ERR_REMOTE_AUTH_FAILED
                else -> OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT
            }
            throw OsirisContractException(
                code,
                "Remote worker rejected the dispatch with HTTP ${response.statusCode}"
            )
        }

        val receipt = parseReceipt(response.body, executionId)
        val artifacts = decodeVerifiedArtifacts(receipt)

        val finishedAt = receipt.finishedAtEpochMs.coerceAtLeast(nowEpochMs)
        evidenceLedger.appendEvent(
            executionId = executionId,
            eventType = "REMOTE_RECEIPT_VERIFIED",
            payload = "job=${receipt.jobId}|status=${receipt.status}" +
                "|artifacts=${artifacts.keys.sorted().joinToString(",")}",
            timestampEpochMs = finishedAt
        )

        // 5. Evaluation is derived from the worker's own reported assertions, never invented.
        val evaluationReport = evaluatorEngine.evaluateExecution(
            executionId = executionId,
            adapterType = ExecutionAdapterType.REMOTE_CLOUD_WORKER,
            evaluatorBlock = { receipt.tests }
        )

        val manifest = EvidenceManifest(
            schemaVersion = "1.0",
            executionId = executionId,
            repositoryCommit = receipt.repositoryCommit,
            genomeRevision = receipt.genomeRevision.ifBlank { dnaValidation.genomeDigestSha256.take(16) },
            policyRevision = receipt.policyRevision,
            mode = ExecutionMode.REMOTE_WORKSTATION,
            startedAtEpochMs = receipt.startedAtEpochMs,
            finishedAtEpochMs = finishedAt,
            artifactDigests = artifacts.mapValues { (_, bytes) -> CapabilityCryptoSigner.sha256Hex(bytes) },
            approvalReceiptId = grant.grantId,
            claimCeiling = "REMOTE_EXECUTION_MEASURED_UNDER_AUTHENTICATED_DISPATCH"
        )

        return RemoteExecutionResult(
            executionId = executionId,
            remoteJobId = receipt.jobId,
            evaluationReport = evaluationReport,
            evidenceManifest = manifest,
            artifactBytes = artifacts
        )
    }

    private fun validateCredentials(credentials: RemoteEndpointCredentials) {
        if (!credentials.endpointUrl.startsWith("https://")) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_REMOTE_AUTH_FAILED,
                "Remote execution requires an https:// endpoint"
            )
        }
        if (credentials.bearerToken.isBlank()) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_REMOTE_AUTH_FAILED,
                "Remote execution requires a non-blank bearer token"
            )
        }
        if (!PIN_HEX.matches(credentials.serverCertSha256Pin)) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_REMOTE_AUTH_FAILED,
                "Remote execution requires a 64-hex SHA-256 certificate pin"
            )
        }
    }

    private fun buildRequestPayload(
        executionId: String,
        intent: OsirisTaskIntent,
        grant: CapabilityGrant,
        genomeDigest: String,
        idempotencyKey: String,
        nowEpochMs: Long
    ): JsonObject = buildJsonObject {
        put("schema_version", REQUEST_SCHEMA)
        put("execution_id", executionId)
        put("task_id", intent.taskId)
        put("title", intent.title)
        put("prompt", intent.promptBody)
        put("grant_id", grant.grantId)
        put("genome_digest_sha256", genomeDigest)
        put("policy_digest_sha256", CapabilityCryptoSigner.sha256Hex("${grant.grantId}|${intent.taskId}"))
        put("deadline_ms", (SubstrateInvariants.NODE_BETA_HORIZON_SEC * 1000.0).toLong())
        put("requested_at_epoch_ms", nowEpochMs)
        put("idempotency_key", idempotencyKey)
        put("requested_capabilities", buildJsonArray {
            intent.requestedCapabilities.forEach { add(kotlinx.serialization.json.JsonPrimitive(it)) }
        })
    }

    /**
     * A receipt is accepted only when it declares the expected schema, carries a stable job id,
     * names the revisions it ran under, and reports at least one assertion. Anything else is a
     * typed failure: the adapter will not manufacture the missing fields.
     */
    private fun parseReceipt(body: ByteArray, executionId: String): RemoteReceipt {
        if (body.isEmpty()) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT,
                "Remote worker returned an empty receipt body"
            )
        }
        val root = runCatching {
            json.parseToJsonElement(String(body, StandardCharsets.UTF_8)).jsonObject
        }.getOrElse {
            throw OsirisContractException(
                OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT,
                "Remote receipt is not valid JSON (${it.javaClass.simpleName})"
            )
        }

        val schema = root["schema_version"]?.jsonPrimitive?.contentOrNull.orEmpty()
        if (schema != RECEIPT_SCHEMA) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT,
                "Unsupported receipt schema_version '$schema' (expected '$RECEIPT_SCHEMA')"
            )
        }
        val receiptExecutionId = root["execution_id"]?.jsonPrimitive?.contentOrNull.orEmpty()
        if (receiptExecutionId != executionId) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT,
                "Receipt execution_id '$receiptExecutionId' does not match dispatch '$executionId'"
            )
        }
        val jobId = root["job_id"]?.jsonPrimitive?.contentOrNull.orEmpty()
        if (jobId.isBlank()) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT,
                "Receipt carries no job_id; the remote effect cannot be cited"
            )
        }
        val repositoryCommit = root["repository_commit"]?.jsonPrimitive?.contentOrNull.orEmpty()
        if (repositoryCommit.isBlank()) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT,
                "Receipt carries no repository_commit; provenance is incomplete"
            )
        }
        val policyRevision = root["policy_revision"]?.jsonPrimitive?.contentOrNull.orEmpty()
        if (policyRevision.isBlank()) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT,
                "Receipt carries no policy_revision; provenance is incomplete"
            )
        }

        val tests = root["tests"]?.jsonArray?.mapNotNull { element ->
            val obj = element as? JsonObject ?: return@mapNotNull null
            val id = obj["id"]?.jsonPrimitive?.contentOrNull.orEmpty()
            if (id.isBlank()) return@mapNotNull null
            val outcome = when (obj["status"]?.jsonPrimitive?.contentOrNull?.uppercase()) {
                "TESTED_PASS" -> EvaluationOutcome.TESTED_PASS
                "TESTED_FAIL" -> EvaluationOutcome.TESTED_FAIL
                "BLOCKED" -> EvaluationOutcome.BLOCKED
                else -> EvaluationOutcome.INCONCLUSIVE
            }
            TestResult(
                testId = id,
                title = obj["title"]?.jsonPrimitive?.contentOrNull ?: id,
                status = outcome,
                durationMs = obj["duration_ms"]?.jsonPrimitive?.longOrNull ?: 0L,
                message = obj["message"]?.jsonPrimitive?.contentOrNull.orEmpty()
            )
        }.orEmpty()
        if (tests.isEmpty()) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT,
                "Receipt reports no test assertions; an empty evaluation is not evidence"
            )
        }

        val artifacts = root["artifacts"]?.jsonArray?.mapNotNull { element ->
            val obj = element as? JsonObject ?: return@mapNotNull null
            val name = obj["name"]?.jsonPrimitive?.contentOrNull.orEmpty()
            if (name.isBlank() || name.contains("..") || name.startsWith("/")) return@mapNotNull null
            RemoteArtifact(
                name = name,
                sha256 = obj["sha256"]?.jsonPrimitive?.contentOrNull.orEmpty(),
                contentB64 = obj["content_b64"]?.jsonPrimitive?.contentOrNull.orEmpty()
            )
        }.orEmpty()

        return RemoteReceipt(
            jobId = jobId,
            status = root["status"]?.jsonPrimitive?.contentOrNull?.uppercase() ?: "UNKNOWN",
            repositoryCommit = repositoryCommit,
            genomeRevision = root["genome_revision"]?.jsonPrimitive?.contentOrNull.orEmpty(),
            policyRevision = policyRevision,
            startedAtEpochMs = root["started_at_epoch_ms"]?.jsonPrimitive?.longOrNull ?: 0L,
            finishedAtEpochMs = root["finished_at_epoch_ms"]?.jsonPrimitive?.longOrNull ?: 0L,
            tests = tests,
            artifacts = artifacts,
            metrics = root["metrics"]?.jsonObject?.mapValues {
                it.value.jsonPrimitive.doubleOrNull ?: 0.0
            }.orEmpty()
        )
    }

    /**
     * Every declared artifact must base64-decode and re-hash to the digest the worker claimed.
     * A mismatch is tampering, not a retryable condition.
     */
    private fun decodeVerifiedArtifacts(receipt: RemoteReceipt): Map<String, ByteArray> {
        if (receipt.artifacts.isEmpty()) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT,
                "Receipt declares no artifacts; there is nothing to verify"
            )
        }
        val decoded = LinkedHashMap<String, ByteArray>()
        for (artifact in receipt.artifacts) {
            val bytes = runCatching { Base64.getDecoder().decode(artifact.contentB64) }.getOrElse {
                throw OsirisContractException(
                    OsirisErrorCode.ERR_EVIDENCE_TAMPERED,
                    "Artifact '${artifact.name}' is not valid base64"
                )
            }
            if (artifact.sha256.isBlank()) {
                throw OsirisContractException(
                    OsirisErrorCode.ERR_EVIDENCE_TAMPERED,
                    "Artifact '${artifact.name}' declares no sha256"
                )
            }
            val actual = CapabilityCryptoSigner.sha256Hex(bytes)
            if (!actual.equals(artifact.sha256, ignoreCase = true)) {
                throw OsirisContractException(
                    OsirisErrorCode.ERR_EVIDENCE_TAMPERED,
                    "Artifact '${artifact.name}' digest mismatch (declared ${artifact.sha256.take(12)}…, " +
                        "actual ${actual.take(12)}…)"
                )
            }
            decoded[artifact.name] = bytes
        }
        return decoded
    }

    private data class RemoteArtifact(
        val name: String,
        val sha256: String,
        val contentB64: String
    )

    private data class RemoteReceipt(
        val jobId: String,
        val status: String,
        val repositoryCommit: String,
        val genomeRevision: String,
        val policyRevision: String,
        val startedAtEpochMs: Long,
        val finishedAtEpochMs: Long,
        val tests: List<TestResult>,
        val artifacts: List<RemoteArtifact>,
        val metrics: Map<String, Double>
    )

    private fun CapabilityGrant.payloadDigestOrTaskDigest(intent: OsirisTaskIntent): String =
        CapabilityCryptoSigner.sha256Hex("${intent.taskId}|${intent.promptBody}")

    companion object {
        const val REQUEST_SCHEMA = "osiris.remote-worker.request.v1"
        const val RECEIPT_SCHEMA = "osiris.remote-worker.receipt.v1"
        private val PIN_HEX = Regex("^[0-9a-fA-F]{64}$")
    }
}
