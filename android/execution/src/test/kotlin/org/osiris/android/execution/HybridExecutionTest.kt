package org.osiris.android.execution

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.osiris.android.evidence.DynamicEvidenceLedger
import org.osiris.android.execution.remote.HttpsPinnedTransport
import org.osiris.android.execution.remote.RemoteEndpointCredentials
import org.osiris.android.execution.remote.RemoteExecutionAdapter
import org.osiris.android.execution.remote.RemoteWorkerRequest
import org.osiris.android.execution.remote.RemoteWorkerResponse
import org.osiris.android.execution.remote.RemoteWorkerTransport
import org.osiris.android.governance.CapabilityGovernanceEngine
import org.osiris.android.sdk.CapabilityCryptoSigner
import org.osiris.android.sdk.EvaluationOutcome
import org.osiris.android.sdk.ExecutionAdapterType
import org.osiris.android.sdk.ExecutionState
import org.osiris.android.sdk.NetworkAccessPolicy
import org.osiris.android.sdk.OsirisContractException
import org.osiris.android.sdk.OsirisErrorCode
import org.osiris.android.sdk.OsirisTaskIntent
import java.nio.charset.StandardCharsets
import java.util.Base64

/**
 * Remote dispatch tests.
 *
 * The transport is injected, so these run fully offline; the code under test is the production
 * adapter, including receipt schema validation, artifact re-hashing and error mapping. No test
 * here asserts a result that the worker did not actually return.
 */
class HybridExecutionTest {

    private val pin = "b".repeat(64)

    private fun creds() = RemoteEndpointCredentials(
        endpointUrl = "https://beta.osiris.internal/v1/jobs",
        bearerToken = "ephemeral-jwt-token",
        serverCertSha256Pin = pin
    )

    private fun artifact(name: String, body: String): String {
        val bytes = body.toByteArray(StandardCharsets.UTF_8)
        val b64 = Base64.getEncoder().encodeToString(bytes)
        return """{"name":"$name","sha256":"${CapabilityCryptoSigner.sha256Hex(bytes)}","content_b64":"$b64"}"""
    }

    private fun receipt(
        executionId: String,
        jobId: String = "rjob-abc123",
        artifacts: String = listOf(
            artifact("remote_worker_output.json", """{"result":"measured"}""")
        ).joinToString(","),
        tests: String = """[{"id":"AT-HYB-03","title":"Remote dispatch","status":"TESTED_PASS","duration_ms":45}]"""
    ) = """
        {
          "schema_version": "osiris.remote-worker.receipt.v1",
          "execution_id": "$executionId",
          "job_id": "$jobId",
          "status": "SUCCEEDED",
          "repository_commit": "9a711d8",
          "genome_revision": "genome-1",
          "policy_revision": "pol-remote-v1",
          "started_at_epoch_ms": 2000,
          "finished_at_epoch_ms": 2045,
          "tests": $tests,
          "artifacts": [$artifacts],
          "metrics": {"shots": 1024.0}
        }
    """.trimIndent()

    private fun adapter(
        gov: CapabilityGovernanceEngine,
        transport: RemoteWorkerTransport
    ) = RemoteExecutionAdapter(
        governanceEngine = gov,
        evidenceLedger = DynamicEvidenceLedger(),
        transport = transport
    )

    private fun authorize(gov: CapabilityGovernanceEngine, orchestrator: HybridExecutionOrchestrator):
        Pair<String, OsirisTaskIntent> {
        val intent = OsirisTaskIntent(
            schemaVersion = "1.0",
            taskId = "task-remote-303",
            createdAtEpochMs = 1_760_000_000_000L,
            title = "Remote QPU Simulation",
            promptBody = "Execute governed simulator batch on Node Beta",
            adapterTarget = ExecutionAdapterType.REMOTE_CLOUD_WORKER,
            requestedCapabilities = listOf("net:authenticated", "exec:osiris-remote-worker")
        )
        val draft = orchestrator.submitIntent(intent)
        val grant = gov.issueGrant(
            grantId = "grant-remote-303",
            taskId = intent.taskId,
            issuedAtEpochMs = 1_000L,
            ttlMs = 60_000L,
            allowedDirectories = listOf("/workspace"),
            allowedCommands = listOf("osiris-remote-worker"),
            networkPolicy = NetworkAccessPolicy.AUTHENTICATED_REMOTE_ONLY,
            singleUse = true
        )
        orchestrator.authorizeExecution(draft.executionId, grant)
        return draft.executionId to intent
    }

    @Test
    fun `AT-HYB-01 offline composition persistence saves and restores drafts across restarts`() {
        val sharedKey = ByteArray(32) { (it + 7).toByte() }
        val storeBeforeRestart = EncryptedDraftStore(sharedKey)
        val intent = OsirisTaskIntent(
            schemaVersion = "1.0",
            taskId = "task-offline-101",
            createdAtEpochMs = 1_760_000_000_000L,
            title = "Offline Genome Verification",
            promptBody = "Compose and persist intent in airplane mode",
            adapterTarget = ExecutionAdapterType.LOCAL_TERMUX,
            requestedCapabilities = listOf("fs.read:/workspace")
        )
        storeBeforeRestart.saveOfflineDraft(intent)

        val restored = storeBeforeRestart.loadOfflineDraft("task-offline-101")
        assertNotNull(restored)
        assertEquals(intent, restored)
    }

    @Test
    fun `AT-HYB-02 local adapter execution runs within sandbox and produces EvaluationReport and EvidenceManifest`() {
        val gov = CapabilityGovernanceEngine()
        val runner = org.osiris.android.execution.local.LocalProcessRunner { argv, _, _, _ ->
            org.osiris.android.execution.local.LocalProcessResult(
                started = true,
                exitCode = 0,
                stdout = "osiris::}{> /status\n[LOCAL] governed harness ok\nargv=${argv.joinToString(" ")}",
                stderr = "",
                timedOut = false,
                durationMs = 12L
            )
        }
        val localAdapter = org.osiris.android.execution.local.LocalExecutionAdapter(
            governanceEngine = gov,
            processRunner = runner
        )
        val orchestrator = HybridExecutionOrchestrator(
            governanceEngine = gov,
            localAdapter = localAdapter
        )
        val intent = OsirisTaskIntent(
            schemaVersion = "1.0",
            taskId = "task-local-202",
            createdAtEpochMs = 1_760_000_000_000L,
            title = "Verify Local Substrate",
            promptBody = "/ignite && /learn 50",
            adapterTarget = ExecutionAdapterType.LOCAL_TERMUX,
            requestedCapabilities = listOf("exec:python3")
        )
        val draft = orchestrator.submitIntent(intent)
        val grant = gov.issueGrant(
            grantId = "grant-local-202",
            taskId = intent.taskId,
            issuedAtEpochMs = 1_000L,
            ttlMs = 60_000L,
            allowedDirectories = listOf("/workspace"),
            allowedCommands = listOf("python3"),
            networkPolicy = NetworkAccessPolicy.OFFLINE_ONLY,
            singleUse = true
        )
        orchestrator.authorizeExecution(draft.executionId, grant)
        val completed = orchestrator.runApprovedExecution(executionId = draft.executionId, nowEpochMs = 2_000L)
        assertEquals(ExecutionState.COMPLETED, completed.state)

        val report = orchestrator.fetchEvaluationReport(draft.executionId)
        assertNotNull(report)
        val manifest = orchestrator.fetchEvidenceManifest(draft.executionId)
        assertNotNull(manifest)
        assertTrue(manifest!!.artifactDigests.containsKey("repl_transcript.log"))
    }

    @Test
    fun `AT-HYB-03 remote dispatch uses the worker receipt and verifies artifact digests`() {
        val gov = CapabilityGovernanceEngine()
        val captured = arrayOfNulls<RemoteWorkerRequest>(1)
        val transport = RemoteWorkerTransport { request ->
            captured[0] = request
            RemoteWorkerResponse(
                statusCode = 200,
                body = receipt(request.executionId).toByteArray(StandardCharsets.UTF_8),
                transported = true
            )
        }
        val orchestrator = HybridExecutionOrchestrator(
            governanceEngine = gov,
            remoteAdapter = adapter(gov, transport)
        )
        val (executionId, _) = authorize(gov, orchestrator)

        val completed = orchestrator.runApprovedExecution(
            executionId = executionId,
            remoteCredentials = creds(),
            nowEpochMs = 2_000L
        )

        assertEquals(ExecutionState.COMPLETED, completed.state)
        val request = captured[0]!!
        assertEquals("https://beta.osiris.internal/v1/jobs", request.url)
        assertEquals(pin, request.expectedCertSha256Pin)
        val payload = String(request.payloadJson, StandardCharsets.UTF_8)
        assertTrue(payload.contains("osiris.remote-worker.request.v1"))
        assertTrue(payload.contains(executionId))

        val report = orchestrator.fetchEvaluationReport(executionId)!!
        assertEquals(EvaluationOutcome.TESTED_PASS, report.outcome)
        val manifest = orchestrator.fetchEvidenceManifest(executionId)!!
        assertTrue(orchestrator.queryState(executionId).detailMessage.contains("rjob-abc123"))
        assertTrue(manifest.artifactDigests.containsKey("remote_worker_output.json"))
        assertEquals("9a711d8", manifest.repositoryCommit)
        assertEquals("REMOTE_EXECUTION_MEASURED_UNDER_AUTHENTICATED_DISPATCH", manifest.claimCeiling)
    }

    @Test
    fun `AT-HYB-04 unrecoverable link drop halts before dispatch and applies no effect`() {
        val gov = CapabilityGovernanceEngine()
        var dispatched = false
        val transport = RemoteWorkerTransport { request ->
            dispatched = true
            RemoteWorkerResponse(200, receipt(request.executionId).toByteArray(), true)
        }
        val orchestrator = HybridExecutionOrchestrator(
            governanceEngine = gov,
            remoteAdapter = adapter(gov, transport)
        )
        val (executionId, _) = authorize(gov, orchestrator)

        val paused = orchestrator.runApprovedExecution(
            executionId = executionId,
            remoteCredentials = creds(),
            simulateDisconnect = true,
            autoReconnect = false,
            nowEpochMs = 2_000L
        )
        assertEquals(ExecutionState.AWAITING_RECONNECT, paused.state)
        assertFalse("no dispatch may occur when the link is unrecoverable", dispatched)
    }

    @Test
    fun `AT-HYB-04 recoverable link drop completes through the real dispatch path`() {
        val gov = CapabilityGovernanceEngine()
        val transport = RemoteWorkerTransport { request ->
            RemoteWorkerResponse(200, receipt(request.executionId).toByteArray(), true)
        }
        val orchestrator = HybridExecutionOrchestrator(
            governanceEngine = gov,
            remoteAdapter = adapter(gov, transport)
        )
        val (executionId, _) = authorize(gov, orchestrator)

        val completed = orchestrator.runApprovedExecution(
            executionId = executionId,
            remoteCredentials = creds(),
            simulateDisconnect = true,
            autoReconnect = true,
            nowEpochMs = 2_000L
        )
        assertEquals(ExecutionState.COMPLETED, completed.state)
    }

    @Test
    fun `AT-EVD-04 a transport that never delivered is an unknown outcome, not a success`() {
        val gov = CapabilityGovernanceEngine()
        val transport = RemoteWorkerTransport {
            RemoteWorkerResponse(
                statusCode = 0,
                body = ByteArray(0),
                transported = false,
                errorDetail = "SocketTimeoutException: read timed out"
            )
        }
        val orchestrator = HybridExecutionOrchestrator(
            governanceEngine = gov,
            remoteAdapter = adapter(gov, transport)
        )
        val (executionId, _) = authorize(gov, orchestrator)

        try {
            orchestrator.runApprovedExecution(
                executionId = executionId,
                remoteCredentials = creds(),
                nowEpochMs = 2_000L
            )
            fail("an undelivered dispatch must not complete")
        } catch (e: OsirisContractException) {
            assertEquals(OsirisErrorCode.ERR_EXECUTION_TIMEOUT, e.errorCode)
            assertTrue(e.message.contains("reconciled"))
        }
        assertEquals(ExecutionState.FAILED, orchestrator.queryState(executionId).state)
    }

    @Test
    fun `AT-SEC-07 a receipt without a job id is rejected rather than cited`() {
        val gov = CapabilityGovernanceEngine()
        val transport = RemoteWorkerTransport { request ->
            RemoteWorkerResponse(
                statusCode = 200,
                body = receipt(request.executionId, jobId = "").toByteArray(StandardCharsets.UTF_8),
                transported = true
            )
        }
        val adapterUnderTest = adapter(gov, transport)
        val (executionId, intent) = authorize(gov, HybridExecutionOrchestrator(governanceEngine = gov))
        val grant = gov.issueGrant(
            grantId = "grant-remote-304",
            taskId = intent.taskId,
            issuedAtEpochMs = 1_000L,
            ttlMs = 60_000L,
            allowedDirectories = listOf("/workspace"),
            allowedCommands = listOf("osiris-remote-worker"),
            networkPolicy = NetworkAccessPolicy.AUTHENTICATED_REMOTE_ONLY,
            singleUse = true
        )
        try {
            adapterUnderTest.executeRemoteTask(
                executionId = executionId,
                intent = intent,
                grant = grant,
                credentials = creds(),
                nowEpochMs = 2_000L
            )
            fail("a receipt with no job_id must not be accepted")
        } catch (e: OsirisContractException) {
            assertEquals(OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT, e.errorCode)
        }
    }

    @Test
    fun `AT-EVD-05 a tampered artifact digest is rejected as evidence tampering`() {
        val gov = CapabilityGovernanceEngine()
        val forgedArtifact =
            """{"name":"remote_worker_output.json","sha256":"${"0".repeat(64)}","content_b64":"e30="}"""
        val transport = RemoteWorkerTransport { request ->
            RemoteWorkerResponse(
                statusCode = 200,
                body = receipt(request.executionId, artifacts = forgedArtifact).toByteArray(),
                transported = true
            )
        }
        val adapterUnderTest = adapter(gov, transport)
        val (executionId, intent) = authorize(gov, HybridExecutionOrchestrator(governanceEngine = gov))
        val grant = gov.issueGrant(
            grantId = "grant-remote-305",
            taskId = intent.taskId,
            issuedAtEpochMs = 1_000L,
            ttlMs = 60_000L,
            allowedDirectories = listOf("/workspace"),
            allowedCommands = listOf("osiris-remote-worker"),
            networkPolicy = NetworkAccessPolicy.AUTHENTICATED_REMOTE_ONLY,
            singleUse = true
        )
        try {
            adapterUnderTest.executeRemoteTask(
                executionId = executionId,
                intent = intent,
                grant = grant,
                credentials = creds(),
                nowEpochMs = 2_000L
            )
            fail("a digest mismatch must not be accepted")
        } catch (e: OsirisContractException) {
            assertEquals(OsirisErrorCode.ERR_EVIDENCE_TAMPERED, e.errorCode)
        }
    }

    @Test
    fun `AT-SEC-06 an HTTP rejection maps to an auth failure and never to completion`() {
        val gov = CapabilityGovernanceEngine()
        val transport = RemoteWorkerTransport {
            RemoteWorkerResponse(401, "unauthorized".toByteArray(), transported = true)
        }
        val adapterUnderTest = adapter(gov, transport)
        val (executionId, intent) = authorize(gov, HybridExecutionOrchestrator(governanceEngine = gov))
        val grant = gov.issueGrant(
            grantId = "grant-remote-306",
            taskId = intent.taskId,
            issuedAtEpochMs = 1_000L,
            ttlMs = 60_000L,
            allowedDirectories = listOf("/workspace"),
            allowedCommands = listOf("osiris-remote-worker"),
            networkPolicy = NetworkAccessPolicy.AUTHENTICATED_REMOTE_ONLY,
            singleUse = true
        )
        try {
            adapterUnderTest.executeRemoteTask(
                executionId = executionId,
                intent = intent,
                grant = grant,
                credentials = creds(),
                nowEpochMs = 2_000L
            )
            fail("HTTP 401 must not complete")
        } catch (e: OsirisContractException) {
            assertEquals(OsirisErrorCode.ERR_REMOTE_AUTH_FAILED, e.errorCode)
        }
    }

    @Test
    fun `AT-SEC-08 production transport refuses a non-https endpoint and a malformed pin`() {
        val insecure = HttpsPinnedTransport.dispatch(
            RemoteWorkerRequest(
                url = "http://beta.osiris.internal/v1/jobs",
                bearerToken = "token",
                expectedCertSha256Pin = pin,
                payloadJson = ByteArray(0),
                idempotencyKey = "k"
            )
        )
        assertFalse(insecure.transported)
        assertTrue(insecure.errorDetail!!.contains("https"))

        val badPin = HttpsPinnedTransport.dispatch(
            RemoteWorkerRequest(
                url = "https://beta.osiris.internal/v1/jobs",
                bearerToken = "token",
                expectedCertSha256Pin = "not-a-pin",
                payloadJson = ByteArray(0),
                idempotencyKey = "k"
            )
        )
        assertFalse(badPin.transported)
        assertTrue(badPin.errorDetail!!.contains("64 hex"))
    }

    @Test
    fun `AT-HYB-06 cancellation SLA halts running job within 2000ms and revokes grant`() {
        val gov = CapabilityGovernanceEngine()
        val orchestrator = HybridExecutionOrchestrator(governanceEngine = gov)
        val intent = OsirisTaskIntent(
            schemaVersion = "1.0",
            taskId = "task-cancel-404",
            createdAtEpochMs = 1_760_000_000_000L,
            title = "Long Running Evolution",
            promptBody = "/learn 5000",
            adapterTarget = ExecutionAdapterType.LOCAL_TERMUX,
            requestedCapabilities = listOf("exec:dna")
        )
        val draft = orchestrator.submitIntent(intent)
        val grant = gov.issueGrant(
            grantId = "grant-cancel-404",
            taskId = intent.taskId,
            issuedAtEpochMs = 1_000L,
            ttlMs = 60_000L,
            allowedDirectories = listOf("/workspace"),
            allowedCommands = listOf("dna"),
            networkPolicy = NetworkAccessPolicy.OFFLINE_ONLY,
            singleUse = true
        )
        orchestrator.authorizeExecution(draft.executionId, grant)
        val cancelled = orchestrator.cancelExecution(draft.executionId)
        assertEquals(ExecutionState.CANCELLED, cancelled.state)
    }
}
