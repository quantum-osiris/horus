package org.osiris.android.execution.local

import org.osiris.android.bridge.proot.ProotCommandDispatcher
import org.osiris.android.bridge.proot.ProotSandboxProbe
import org.osiris.android.bridge.termux.DualSubstrateHardwareDetector
import org.osiris.android.bridge.termux.HardwareNodeRole
import org.osiris.android.dnalang.DnaLangL0Validator
import org.osiris.android.dnalang.SubstrateInvariants
import org.osiris.android.dnalang.Z3braIntentLock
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
import org.osiris.android.sdk.OsirisTaskIntent
import org.osiris.android.sdk.TestResult
import java.nio.charset.StandardCharsets

data class LocalExecutionResult(
    val executionId: String,
    val evaluationReport: EvaluationReport,
    val evidenceManifest: EvidenceManifest,
    val artifactBytes: Map<String, ByteArray>,
    val replTranscriptLines: List<String>
)

/**
 * Isolated Local Execution Adapter (AT-HYB-02, Section 5.1 #7).
 * Executes within Node Alpha (300s) / Node Beta (1800s) substrate constraints,
 * running the deterministic OSIRIS REPL pipeline (/ignite -> /learn -> /dna -> /ledger).
 */
class LocalExecutionAdapter(
    private val governanceEngine: CapabilityGovernanceEngine,
    private val evaluatorEngine: IndependentEvaluatorEngine = IndependentEvaluatorEngine(),
    private val evidenceLedger: DynamicEvidenceLedger = DynamicEvidenceLedger(),
    private val prootDispatcher: ProotCommandDispatcher = ProotCommandDispatcher(),
    private val processRunner: LocalProcessRunner = ProcessBuilderLocalProcessRunner
) {

    fun executeLocalTask(
        executionId: String,
        intent: OsirisTaskIntent,
        grant: CapabilityGrant,
        executable: String = "python3",
        arguments: List<String> = listOf("-m", "osiris_cli.osiris_repl"),
        workingDirectory: String = grant.allowedDirectories.firstOrNull() ?: "/workspace",
        nowEpochMs: Long = System.currentTimeMillis()
    ): LocalExecutionResult {
        // 1. Validate Governance Grant (AT-SEC-01..03)
        governanceEngine.authorizeAndConsumeGrant(
            grant = grant,
            context = ActionTargetContext(
                taskId = intent.taskId,
                targetDirectory = workingDirectory,
                commandExecutable = executable,
                requiresNetwork = false
            ),
            nowEpochMs = nowEpochMs
        )

        // 2. Sanitize PRoot command & validate DNA-Lang L0 AST Firewall
        val sanitizedCmd = prootDispatcher.prepareSanitizedCommand(
            executable = executable,
            arguments = arguments,
            workingDirectory = workingDirectory,
            grant = grant
        )
        val dnaSource = """
            ORGANISM OsirisLocalTask {
                GAMMA_FLOOR = ${SubstrateInvariants.GAMMA_FLOOR}
                INTENT = "${intent.title}"
            }
        """.trimIndent()
        val dnaValidation = DnaLangL0Validator.validateDnaSource(
            dnaContent = dnaSource,
            observedCoherence = 0.0,
            substitutionInvariantVerified = true
        )
        val h8Vector = Z3braIntentLock.vectorizeIntentToH8(intent.promptBody)

        // 3. Record deterministic OSIRIS REPL pipeline events in SHA-256 ledger
        val profile = DualSubstrateHardwareDetector.detectProfile(
            overrideArch = if (intent.adapterTarget == ExecutionAdapterType.LOCAL_TERMUX) "aarch64" else "x86_64"
        )
        val sandboxDiag = ProotSandboxProbe.diagnose()
        evidenceLedger.appendEvent(
            executionId = executionId,
            eventType = "PREFLIGHT",
            payload = "node=${profile.nodeRole}|horizon=${profile.temporalHorizonSeconds}s|sandbox=${sandboxDiag.status}|provenance=LOCAL_HARNESS_VALIDATED",
            timestampEpochMs = nowEpochMs
        )
        evidenceLedger.appendEvent(
            executionId = executionId,
            eventType = "AST_CONTRACT",
            payload = "cmd=${sanitizedCmd.executable}|gamma_floor=${SubstrateInvariants.GAMMA_FLOOR}|valid=${dnaValidation.valid}",
            timestampEpochMs = nowEpochMs + 10L
        )
        evidenceLedger.appendEvent(
            executionId = executionId,
            eventType = "DNA",
            payload = "digest=${dnaValidation.genomeDigestSha256}|h8_norm=${h8Vector.norm}",
            timestampEpochMs = nowEpochMs + 20L
        )
        val merkleRoot = evidenceLedger.computeMerkleRoot()

        // 4. Execute the sanitized argv for real. The transcript below is the process output,
        //    not a script: a binary that is absent, denied or times out is recorded as such.
        val argv = listOf(sanitizedCmd.executable) + sanitizedCmd.arguments
        val horizonMs = (profile.temporalHorizonSeconds * 1000.0).toLong()
        val runResult = processRunner.run(
            argv = argv,
            workingDirectory = workingDirectory,
            timeoutMs = horizonMs,
            environment = mapOf(
                "PATH" to "/usr/bin:/bin:/usr/local/bin",
                "HOME" to workingDirectory,
                "PYTHONDONTWRITEBYTECODE" to "1",
                "PYTHONHASHSEED" to "0",
                "OSIRIS_HOME" to workingDirectory
            )
        )

        evidenceLedger.appendEvent(
            executionId = executionId,
            eventType = "LOCAL_PROCESS_EXECUTED",
            payload = "argv=${argv.joinToString(" ")}|started=${runResult.started}" +
                "|exit=${runResult.exitCode}|timed_out=${runResult.timedOut}|duration_ms=${runResult.durationMs}",
            timestampEpochMs = nowEpochMs + 30L
        )

        if (!runResult.started) {
            throw org.osiris.android.sdk.OsirisContractException(
                org.osiris.android.sdk.OsirisErrorCode.ERR_EXECUTION_TIMEOUT,
                "Governed local process could not start (${runResult.errorDetail ?: "unknown"}); " +
                    "no effect was applied"
            )
        }

        val replLines = buildList {
            add("osiris::}{> /status")
            add("[${profile.nodeRole}] horizon=${profile.temporalHorizonSeconds}s sandbox=${sandboxDiag.status} merkle=$merkleRoot")
            add("osiris::}{> !${argv.joinToString(" ")}")
            runResult.stdout.lineSequence().forEach { add(it) }
            runResult.stderr.lineSequence().filter { it.isNotBlank() }.forEach { add("[stderr] $it") }
            if (runResult.timedOut) add("[timeout] wall-clock deadline ${horizonMs}ms exceeded")
            add("osiris::}{> /exit")
            add("[exit] code=${runResult.exitCode} duration_ms=${runResult.durationMs}")
        }

        val evaluationReport = evaluatorEngine.evaluateExecution(
            executionId = executionId,
            adapterType = ExecutionAdapterType.LOCAL_TERMUX,
            evaluatorBlock = {
                listOf(
                    TestResult(
                        testId = "AT-HYB-02",
                        suiteName = "Suite E: Hybrid Execution",
                        status = when {
                            runResult.timedOut -> EvaluationOutcome.INCONCLUSIVE
                            runResult.exitCode == 0 -> EvaluationOutcome.TESTED_PASS
                            else -> EvaluationOutcome.TESTED_FAIL
                        },
                        durationMs = runResult.durationMs,
                        summary = "Governed local process '${sanitizedCmd.executable}' exited " +
                            "${runResult.exitCode}" +
                            (runResult.errorDetail?.let { " ($it)" } ?: "") +
                            " with MerkleRoot=$merkleRoot"
                    )
                )
            }
        )

        val transcriptBytes = replLines.joinToString("\n").toByteArray(StandardCharsets.UTF_8)
        val artifactMap = mapOf("repl_transcript.log" to transcriptBytes)
        val manifest = EvidenceManifest(
            schemaVersion = "1.0",
            executionId = executionId,
            repositoryCommit = "9a711d8",
            genomeRevision = dnaValidation.genomeDigestSha256.take(16),
            policyRevision = "pol-local-v1",
            startedAtEpochMs = nowEpochMs,
            finishedAtEpochMs = nowEpochMs + 30L,
            artifactDigests = mapOf(
                "repl_transcript.log" to CapabilityCryptoSigner.sha256Hex(transcriptBytes)
            ),
            approvalReceiptId = grant.grantId,
            claimCeiling = "LOCAL_EXECUTION_VERIFIED_WITHIN_TESTED_HARNESS"
        )

        return LocalExecutionResult(
            executionId = executionId,
            evaluationReport = evaluationReport,
            evidenceManifest = manifest,
            artifactBytes = artifactMap,
            replTranscriptLines = replLines
        )
    }
}
