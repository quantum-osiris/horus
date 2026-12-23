package org.osiris.android.execution

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put
import org.osiris.android.bridge.proot.ProotSandboxProbe
import org.osiris.android.governance.ActionTargetContext
import org.osiris.android.governance.AstFirewallSys025
import org.osiris.android.governance.CapabilityGovernanceEngine
import org.osiris.android.governance.ClaimsFirewallSys024
import org.osiris.android.governance.ProvenanceClass
import org.osiris.android.sdk.AcknowledgedDispatchTransitions
import org.osiris.android.sdk.CapabilityCryptoSigner
import org.osiris.android.sdk.DispatchOutcome
import org.osiris.android.sdk.DualNodeProbeSnapshot
import org.osiris.android.sdk.ExecutionAdapterType
import org.osiris.android.sdk.ImeRuntimeGateway
import org.osiris.android.sdk.NetworkAccessPolicy
import org.osiris.android.sdk.OsirisTaskIntent
import org.osiris.android.sdk.VerifiedRuntimeAck
import java.io.BufferedReader
import java.io.File
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL
import java.nio.charset.StandardCharsets
import java.util.concurrent.ConcurrentHashMap

/**
 * Pluggable HTTP transport for deterministic unit testing and live loopback execution.
 */
data class LoopbackHttpResult(
    val statusCode: Int,
    val body: String
)

fun interface LoopbackHttpClient {
    fun request(
        method: String,
        url: String,
        bodyJson: String?,
        connectTimeoutMs: Int,
        readTimeoutMs: Int,
        headers: Map<String, String>
    ): LoopbackHttpResult?
}

object DefaultLoopbackHttpClient : LoopbackHttpClient {
    override fun request(
        method: String,
        url: String,
        bodyJson: String?,
        connectTimeoutMs: Int,
        readTimeoutMs: Int,
        headers: Map<String, String>
    ): LoopbackHttpResult? {
        require(url.startsWith("http://127.0.0.1:") || url.startsWith("http://localhost:")) {
            "SYS-025 violation: LoopbackHttpClient refuses non-loopback endpoint '$url'"
        }
        return try {
            val conn = (URL(url).openConnection() as HttpURLConnection).apply {
                requestMethod = method
                connectTimeout = connectTimeoutMs
                readTimeout = readTimeoutMs
                doInput = true
                if (bodyJson != null) {
                    doOutput = true
                    setRequestProperty("Content-Type", "application/json; charset=utf-8")
                }
                for ((k, v) in headers) setRequestProperty(k, v)
            }
            if (bodyJson != null) {
                OutputStreamWriter(conn.outputStream, StandardCharsets.UTF_8).use { writer ->
                    writer.write(bodyJson)
                    writer.flush()
                }
            }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else (conn.errorStream ?: conn.inputStream)
            val text = BufferedReader(InputStreamReader(stream, StandardCharsets.UTF_8)).use { it.readText() }
            LoopbackHttpResult(statusCode = code, body = text)
        } catch (_: Exception) {
            null
        }
    }
}

/**
 * Live Dual-Node Dispatch Coordinator implementing [ImeRuntimeGateway].
 * Bridges `:keyboard` (zero network) to:
 *  - Node Beta OSIRIS CLI Worker (`http://127.0.0.1:8790`) + RTX 5070 Ti Ollama (`http://127.0.0.1:11435`)
 *  - Node Alpha Edge Bridge (`http://127.0.0.1:8080`) + Alpha Local Ollama (`http://127.0.0.1:11434`)
 *  - Offline AES-256-GCM [EncryptedDraftStore] fallback when tunnels are disconnected.
 */
class NexusDispatchCoordinator(
    private val governanceEngine: CapabilityGovernanceEngine = CapabilityGovernanceEngine(),
    val draftStore: EncryptedDraftStore = EncryptedDraftStore(),
    private val httpClient: LoopbackHttpClient = DefaultLoopbackHttpClient,
    private val alphaBridgeBaseUrl: String = "http://127.0.0.1:8080",
    private val betaCliWorkerBaseUrl: String = "http://127.0.0.1:8790",
    private val betaOllamaBaseUrl: String = "http://127.0.0.1:11435",
    private val betaRequestSigner: BetaClientRequestSigner? = null
) : ImeRuntimeGateway {

    private val json = Json { ignoreUnknownKeys = true }
    private val activeGrantIdsByTask = ConcurrentHashMap<String, String>()
    private val cancelledTasks = ConcurrentHashMap.newKeySet<String>()

    override fun probeDualNodeStatus(): DualNodeProbeSnapshot {
        val now = System.currentTimeMillis()
        var alphaOnline = false
        var alphaModel = "offline"
        httpClient.request("GET", "$alphaBridgeBaseUrl/healthz", null, 600, 800, emptyMap())?.let { res ->
            if (res.statusCode == 200) {
                runCatching {
                    val obj = json.parseToJsonElement(res.body).jsonObject
                    alphaOnline = obj["status"]?.jsonPrimitive?.content == "ONLINE"
                    alphaModel = obj["active_model"]?.jsonPrimitive?.content ?: "edge-ready"
                }
            }
        }

        var betaOnline = false
        var betaModel = "offline"
        httpClient.request("GET", "$betaCliWorkerBaseUrl/healthz", null, 700, 900, emptyMap())?.let { res ->
            if (res.statusCode == 200) {
                runCatching {
                    val obj = json.parseToJsonElement(res.body).jsonObject
                    betaOnline = obj["status"]?.jsonPrimitive?.content == "ONLINE"
                    val firstModel = obj["models"]?.jsonArray?.firstOrNull()?.jsonPrimitive?.content
                    betaModel = firstModel ?: "beta-cli-ready"
                }
            }
        }
        if (!betaOnline) {
            httpClient.request("GET", "$betaOllamaBaseUrl/api/tags", null, 600, 800, emptyMap())?.let { res ->
                if (res.statusCode == 200) {
                    runCatching {
                        val obj = json.parseToJsonElement(res.body).jsonObject
                        val firstName = obj["models"]?.jsonArray?.firstOrNull()
                            ?.jsonObject?.get("name")?.jsonPrimitive?.content
                        if (firstName != null) {
                            betaOnline = true
                            betaModel = firstName
                        }
                    }
                }
            }
        }

        val proot = ProotSandboxProbe.diagnose()
        return DualNodeProbeSnapshot(
            alphaEdgeBridgeOnline = alphaOnline,
            alphaModelLabel = alphaModel,
            betaCliWorkerOnline = betaOnline,
            betaGpuModelLabel = betaModel,
            prootSandboxReady = proot.isSandboxOperational,
            prootSummary = proot.status.name,
            checkedAtEpochMs = now
        )
    }

    override fun dispatchConfirmedIntent(
        intent: OsirisTaskIntent,
        intentDigestSha256: String,
        hmacKey: ByteArray
    ): DispatchOutcome {
        cancelledTasks.remove(intent.taskId)
        ClaimsFirewallSys024.requireClean(intent.promptBody, ProvenanceClass.SIMULATED)
        AstFirewallSys025.requireSafeCodePayload(intent.promptBody, enforceZeroStubs = false)

        val nowMs = System.currentTimeMillis()
        val workDir = File(System.getProperty("java.io.tmpdir") ?: ".").canonicalPath
        val grant = governanceEngine.issueGrant(
            grantId = "grant-${intent.taskId}-$nowMs",
            taskId = intent.taskId,
            issuedAtEpochMs = nowMs,
            ttlMs = 300_000L,
            allowedDirectories = listOf(workDir),
            allowedCommands = listOf("osiris-cli-loopback"),
            networkPolicy = NetworkAccessPolicy.AUTHENTICATED_REMOTE_ONLY,
            singleUse = true
        )
        activeGrantIdsByTask[intent.taskId] = grant.grantId
        val targetCtx = ActionTargetContext(
            taskId = intent.taskId,
            targetDirectory = workDir,
            commandExecutable = "osiris-cli-loopback",
            requiresNetwork = true
        )

        val rawCommand = if (intent.adapterTarget == ExecutionAdapterType.LOCAL_TERMUX &&
            !intent.promptBody.startsWith("/status") &&
            !intent.promptBody.startsWith("/ledger") &&
            !intent.promptBody.startsWith("/diff") &&
            !intent.promptBody.startsWith("/sync") &&
            !intent.promptBody.startsWith("/alpha ")
        ) {
            "/alpha ${intent.promptBody}"
        } else {
            intent.promptBody
        }

        // Primary path: Governed Loopback CLI Worker (:8790, routes both RTX 5070 Ti & signed Alpha Edge IPC)
        val reqBody = buildJsonObject {
            put("task_id", intent.taskId)
            put("intent_digest_sha256", intentDigestSha256)
            put("command", rawCommand)
            put("preferred_model", "qwen2.5-coder:7b")
            put("ack_hmac_key_hex", hmacKey.joinToString("") { "%02x".format(it) })
        }.toString()

        val executeUrl = "$betaCliWorkerBaseUrl/v1/cli/execute"
        val workerRes = httpClient.request(
            method = "POST",
            url = executeUrl,
            bodyJson = reqBody,
            connectTimeoutMs = 1_500,
            readTimeoutMs = 45_000,
            headers = betaRequestSigner
                ?.headersFor("POST", executeUrl, reqBody.toByteArray(StandardCharsets.UTF_8))
                .orEmpty()
        )

        if (cancelledTasks.contains(intent.taskId)) {
            return DispatchOutcome(ok = false, errorSummary = "Cancelled by operator")
        }

        if (workerRes != null && (workerRes.statusCode == 200 || workerRes.statusCode == 422)) {
            return runCatching {
                val obj = json.parseToJsonElement(workerRes.body).jsonObject
                val ok = obj["ok"]?.jsonPrimitive?.booleanOrNull ?: false
                val execId = obj["execution_id"]?.jsonPrimitive?.content ?: "exec-${intent.taskId}"
                val responder = obj["responder_node"]?.jsonPrimitive?.content ?: "node_beta_rtx5070ti"
                val transport = obj["transport"]?.jsonPrimitive?.content ?: "adb_reverse_loopback_8790"
                val ackTs = obj["ack_timestamp_ms"]?.jsonPrimitive?.longOrNull ?: System.currentTimeMillis()
                val ackSig = obj["ack_signature_hex"]?.jsonPrimitive?.content ?: ""
                val output = obj["output_text"]?.jsonPrimitive?.content ?: ""
                val modelUsed = obj["model_used"]?.jsonPrimitive?.content ?: "deterministic"
                val receiptSha = obj["receipt_jcs_sha256"]?.jsonPrimitive?.content ?: ""

                val ack = VerifiedRuntimeAck(
                    executionId = execId,
                    taskId = intent.taskId,
                    intentDigestSha256 = intentDigestSha256,
                    runtimeNodeId = responder,
                    transport = transport,
                    ackTimestampEpochMs = ackTs,
                    signatureHex = ackSig
                )
                AcknowledgedDispatchTransitions.verifyRuntimeAck(
                    ack = ack,
                    expectedTaskId = intent.taskId,
                    expectedIntentDigestSha256 = intentDigestSha256,
                    hmacKey = hmacKey
                )
                governanceEngine.authorizeAndConsumeGrant(grant, targetCtx)
                DispatchOutcome(
                    ok = ok,
                    verifiedAck = ack,
                    outputText = output,
                    responderNode = responder,
                    modelUsed = modelUsed,
                    receiptJcsSha256 = receiptSha,
                    errorSummary = if (ok) null else (obj["error"]?.jsonPrimitive?.content ?: output)
                )
            }.getOrElse { err ->
                DispatchOutcome(ok = false, errorSummary = "ACK verification error: ${err.message}")
            }
        }

        // The worker answered and refused this client, so the tunnel is up: say so instead of "Tunnels offline".
        if (workerRes != null && (workerRes.statusCode == 401 || workerRes.statusCode == 403)) {
            val reason = runCatching {
                json.parseToJsonElement(workerRes.body).jsonObject["error"]?.jsonPrimitive?.content
            }.getOrNull() ?: "HTTP_${workerRes.statusCode}"
            draftStore.saveOfflineDraft(intent)
            return DispatchOutcome(
                ok = false,
                queuedOffline = true,
                errorSummary = "Node Beta refused this phone's key ($reason) — intent encrypted in AES-256-GCM queue " +
                    "(${intent.taskId})"
            )
        }

        // Secondary on-device fallback: Alpha Edge Bridge `/healthz` + `/readyz` deterministic local probe
        val alphaHealth = httpClient.request("GET", "$alphaBridgeBaseUrl/healthz", null, 800, 1_500, emptyMap())
        if (alphaHealth != null && alphaHealth.statusCode == 200 &&
            (intent.promptBody.trim().equals("/status", ignoreCase = true) ||
                intent.adapterTarget == ExecutionAdapterType.LOCAL_TERMUX)
        ) {
            val nowMs = System.currentTimeMillis()
            val execId = "exec-alpha-$nowMs"
            val ack = VerifiedRuntimeAck.issueSignedAck(
                hmacKey = hmacKey,
                executionId = execId,
                taskId = intent.taskId,
                intentDigestSha256 = intentDigestSha256,
                runtimeNodeId = "node_alpha_edge_bridge",
                transport = "loopback_8080",
                ackTimestampEpochMs = nowMs
            )
            val modelName = runCatching {
                json.parseToJsonElement(alphaHealth.body).jsonObject["active_model"]?.jsonPrimitive?.content
            }.getOrNull() ?: "osiris-sovereign-edge-v1"
            val summary = "Node Alpha Edge Bridge ONLINE ($modelName) • Node Beta tunnel offline; local edge status verified."
            val receiptSha = CapabilityCryptoSigner.sha256Hex(summary.toByteArray(StandardCharsets.UTF_8))
            governanceEngine.authorizeAndConsumeGrant(grant, targetCtx)
            return DispatchOutcome(
                ok = true,
                verifiedAck = ack,
                outputText = summary,
                responderNode = "node_alpha_edge_bridge",
                modelUsed = modelName,
                receiptJcsSha256 = receiptSha
            )
        }

        // Offline encrypted queue fallback (AES-256-GCM)
        draftStore.saveOfflineDraft(intent)
        return DispatchOutcome(
            ok = false,
            queuedOffline = true,
            errorSummary = "Tunnels offline — intent encrypted in AES-256-GCM queue (${intent.taskId})"
        )
    }

    override fun cancelInFlight(taskId: String): Boolean {
        cancelledTasks.add(taskId)
        activeGrantIdsByTask.remove(taskId)?.let { grantId ->
            runCatching { governanceEngine.revokeGrant(grantId) }
        }
        return true
    }
}
