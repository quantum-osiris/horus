package org.osiris.android.ime.bridge

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import org.json.JSONObject
import org.osiris.android.execution.BetaClientRequestSigner
import org.osiris.android.execution.BrokerEd25519Crypto
import org.osiris.android.execution.DefaultFixedLengthLoopbackPoster
import org.osiris.android.execution.FixedLengthLoopbackPoster
import org.osiris.android.execution.LoopbackHttpResult
import org.osiris.android.execution.SignedBetaLoopbackPoster
import org.osiris.android.ime.context.EnhanceContext
import org.osiris.android.ime.governance.GovernancePolicyException
import org.osiris.android.ime.governance.Rfc8785Jcs
import org.osiris.android.ime.governance.Sys021EvidenceReceipt
import org.osiris.android.ime.governance.Sys021TextSanitizer
import java.io.File
import java.net.HttpURLConnection
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.net.URI
import java.net.URL
import java.nio.charset.StandardCharsets

enum class SubstrateTarget(val label: String) {
    ALPHA_ON_DEVICE("α NPU/GPU"),
    ALPHA_TERMUX_8765("α Loopback :8765"),
    BETA_WORKSTATION_8790("β RTX-5070Ti :8790"),
    CLOUD_FRONTIER_HTTPS("☁ Cloud HTTPS")
}

enum class GapDisposition {
    READY,
    BLOCKED,
    NEEDS_CLARIFICATION,
    NEEDS_CONTEXT,
    NEEDS_POLICY,
    WAITING_APPROVAL
}

data class SubstrateHealthSnapshot(
    val alphaBridge8080Ready: Boolean = false,
    val alphaHud8765Listening: Boolean = false,
    val betaWorker8790Reachable: Boolean = false,
    // Short operator-facing reason when a port is down ("" when up or unknown).
    val alphaHud8765Reason: String = "",
    val betaWorker8790Reason: String = ""
)

/** Maps a failed loopback TCP connect to a short operator-facing reason. */
object LoopbackProbeReason {
    fun of(error: Throwable?): String = when (error) {
        null -> ""
        is java.net.ConnectException -> "not listening"
        is java.net.SocketTimeoutException -> "timed out"
        is SecurityException -> "blocked by permission"
        else -> "unreachable"
    }
}

data class AdvanceStepResult(
    val iteration: Int,
    val disposition: GapDisposition,
    val proposedText: String,
    val actionFingerprint: String
)

object Sys025StaticFirewall {
    private val FORBIDDEN_CALL_REGEX = Regex(
        pattern = """\b(eval|exec|compile|__import__)\s*\("""
    )

    fun assertSafePayload(cleanText: String) {
        val match = FORBIDDEN_CALL_REGEX.find(cleanText)
        if (match != null) {
            throw GovernancePolicyException(
                422,
                "SYS-025 AST FIREWALL BLOCKED: forbidden primitive '${match.groupValues[1]}()'"
            )
        }
    }
}

object CapabilityGapAnalyzer {
    fun analyzeCandidate(cleanText: String, iteration: Int, maxIterations: Int): GapDisposition {
        if (iteration < 1 || iteration > maxIterations) return GapDisposition.BLOCKED
        if (cleanText.isBlank()) return GapDisposition.NEEDS_CONTEXT
        if (cleanText.length < 4) return GapDisposition.NEEDS_CLARIFICATION
        val destructive = Regex("""\b(rm\s+-rf|mkfs|dd\s+if=|adb\s+uninstall)\b""")
        if (destructive.containsMatchIn(cleanText)) return GapDisposition.WAITING_APPROVAL
        return GapDisposition.READY
    }
}

@Serializable
data class BetaWorkerResponse(
    val ok: Boolean = false,
    val error: String? = null,
    val output_text: String? = null,
    val model_used: String? = null,
    val execution_class: String? = null,
    val execution_id: String? = null,
    val task_id: String? = null,
    val receipt_jcs_sha256: String? = null,
    val responder_node: String? = null,
    /** How many reference items the worker used; null from a worker too old to take any. */
    val context_items_used: Int? = null
)

/** The worker's text, and whether it used the reference items sent with the request. */
data class EnhanceReply(val text: String, val contextItemsUsed: Int?)

/** Refusals from the PC worker, said as what happened and what to do. Pure Kotlin. */
object BetaRefusal {
    const val UNPINNED = "CLIENT_KEY_UNPINNED"

    /** The PC command that allows this phone, or null when [message] is about something else. */
    fun fixCommand(message: String?): String? =
        message?.let { Regex("horus worker allow [0-9a-f]{16}").find(it)?.value }

    fun explain(status: Int, body: String, shortCode: String): String {
        fun refusedFor(code: String) = "\"$code\"" in body
        return when {
            UNPINNED in body && shortCode.isNotEmpty() ->
                "Your PC hasn't allowed this phone yet, so nothing was run. This phone's code is $shortCode. " +
                    "On the PC, check it against `horus worker clients`, then run: " +
                    "horus worker allow ${shortCode.replace(" ", "")}"
            refusedFor("BEARER_TOKEN_REQUIRED") ->
                "Without the USB cable your PC also asks for the HORUS worker token, and this copy of the app " +
                    "doesn't have one. Plug in USB, or install the app from the PC."
            refusedFor("CLIENT_TIMESTAMP_EXPIRED") ->
                "Your PC refused this because its clock and the phone's differ by more than 5 minutes."
            refusedFor("OLLAMA_ENHANCE_FAILED") -> "Your PC answered, but its model didn't: " +
                runCatching { BETA_JSON.decodeFromString<BetaWorkerResponse>(body).output_text }
                    .getOrNull().orEmpty().take(200)
            else -> "β:8790 HTTP $status: ${body.take(200)}"
        }
    }
}

/** ACT-09: last dispatch phase timings (payload build vs sign+transport). */
data class DispatchTiming(
    val payloadBuildMs: Long,
    val signTransportMs: Long,
    val totalMs: Long
)

private val BETA_JSON = Json { ignoreUnknownKeys = true }

/** This app's client key for Node Beta. The private half never leaves the phone. */
fun betaRequestSigner(context: Context): BetaClientRequestSigner {
    val storage = context.createDeviceProtectedStorageContext() ?: context
    return BetaClientRequestSigner(
        BrokerEd25519Crypto.loadOrCreate(File(storage.filesDir, "keys/osiris_broker_client_ed25519.key"))
    )
}

/** The poster the keyboard uses: Node Beta requests signed with this app's client key. */
fun signedBetaPoster(signer: BetaClientRequestSigner): FixedLengthLoopbackPoster =
    SignedBetaLoopbackPoster(signer, bearerToken = org.horus.app.BuildConfig.HORUS_WORKER_TOKEN)

class LoopbackSubstrateDispatcher(
    private val betaPoster: FixedLengthLoopbackPoster = DefaultFixedLengthLoopbackPoster,
    /** This phone's code, for the message shown while the PC has not allowed it. */
    private val clientShortCode: String = ""
) {
    @Volatile
    var lastDispatchTiming: DispatchTiming? = null


    companion object {
        const val LOOPBACK_HOST = "127.0.0.1"
        const val PORT_EDGE_BRIDGE = 8080
        const val PORT_IME_HUD_LOCAL = 8765
        const val PORT_NODE_BETA_WORKER = 8790
        const val LOOPBACK_CONNECT_TIMEOUT_MS = 400
        const val TAILNET_CONNECT_TIMEOUT_MS = 5_000

        const val MAX_HUD_PAYLOAD_BYTES = 65_536
        const val MAX_ADVANCE_ITERATIONS = 3
        const val ADVANCE_TIMEOUT_MS = 120_000L

        fun validateHud8765Headers(
            transferEncoding: String?,
            contentLength: Long?,
            actualBytesSize: Int
        ) {
            if (transferEncoding?.contains("chunked", ignoreCase = true) == true) {
                throw GovernancePolicyException(
                    411,
                    "HTTP 411: Chunked Transfer-Encoding forbidden on 127.0.0.1:8765"
                )
            }
            if (contentLength == null || contentLength < 0L) {
                throw GovernancePolicyException(
                    411,
                    "HTTP 411: Explicit Content-Length required on 127.0.0.1:8765"
                )
            }
            if (contentLength > MAX_HUD_PAYLOAD_BYTES || actualBytesSize > MAX_HUD_PAYLOAD_BYTES) {
                throw GovernancePolicyException(
                    413,
                    "HTTP 413: Payload exceeds 65536-byte ceiling on 127.0.0.1:8765"
                )
            }
        }
    }

    suspend fun probeHealth(): SubstrateHealthSnapshot = withContext(Dispatchers.IO) {
        val bridgeReady = checkHttp200("http://$LOOPBACK_HOST:$PORT_EDGE_BRIDGE/readyz")
        val hudError = probeTcpLoopback(PORT_IME_HUD_LOCAL)
        val betaError = probeTcpLoopback(PORT_NODE_BETA_WORKER)
            ?.let { probeTcp(BetaClientRequestSigner.BETA_TAILNET_HOST, PORT_NODE_BETA_WORKER, 1_500) }
        SubstrateHealthSnapshot(
            alphaBridge8080Ready = bridgeReady,
            alphaHud8765Listening = hudError == null,
            betaWorker8790Reachable = betaError == null,
            alphaHud8765Reason = LoopbackProbeReason.of(hudError),
            betaWorker8790Reason = LoopbackProbeReason.of(betaError)
        )
    }

    suspend fun dispatchAlpha8765Enhance(
        cleanPrompt: String,
        intentName: String,
        receipt: Sys021EvidenceReceipt
    ): String = withContext(Dispatchers.IO) {
        Sys025StaticFirewall.assertSafePayload(cleanPrompt)

        val bodyMap = mapOf(
            "mode" to "enhance",
            "intent" to intentName,
            "prompt" to cleanPrompt,
            "action_fingerprint" to receipt.eventHash,
            "receipt" to mapOf(
                "schema" to receipt.schema,
                "event_hash" to receipt.eventHash,
                "prev_hash" to receipt.prevHash,
                "timestamp_ns" to receipt.timestampNs,
                "monotonic_nonce" to receipt.monotonicNonce,
                "surface_trust" to receipt.surfaceTrust,
                "target_package" to receipt.targetPackage,
                "cursor_selection" to receipt.cursorSelection,
                "payload_sha256" to receipt.payloadSha256,
                "signature_ed25519" to receipt.signatureEd25519Hex,
                "signer_pubkey_ed25519" to receipt.signerPubKeyHex
            )
        )
        val jcsBytes = Rfc8785Jcs.canonicalize(bodyMap).toByteArray(StandardCharsets.UTF_8)
        validateHud8765Headers(
            transferEncoding = null,
            contentLength = jcsBytes.size.toLong(),
            actualBytesSize = jcsBytes.size
        )

        val url = URL("http://$LOOPBACK_HOST:$PORT_IME_HUD_LOCAL/v1/ime/enhance")
        val conn = (url.openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 2_500
            readTimeout = 15_000
            doOutput = true
            setFixedLengthStreamingMode(jcsBytes.size)
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
            setRequestProperty("X-Osiris-Event-Hash", receipt.eventHash)
        }

        try {
            conn.outputStream.use { it.write(jcsBytes) }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val respText = stream?.bufferedReader(StandardCharsets.UTF_8)?.readText().orEmpty()
            if (code !in 200..299) {
                throw GovernancePolicyException(code, "α:8765 returned HTTP $code: $respText")
            }
            val json = JSONObject(respText)
            Sys021TextSanitizer.sanitize(json.optString("enhanced_text", respText)).cleanText
        } finally {
            conn.disconnect()
        }
    }

    /**
     * ACT-03/04: single governed ✨ Enhance round-trip against the Node Beta
     * worker's authenticated HTTP endpoint `/v1/enhance`. The request is signed
     * by [betaPoster] (SEC-010 client-auth headers); the reply text is returned
     * for REVIEW ONLY — the caller must never auto-execute it.
     */
    suspend fun dispatchBeta8790Enhance(
        cleanPrompt: String,
        intentName: String,
        receipt: Sys021EvidenceReceipt,
        preset: String = "grounded_sys024",
        instruction: String = "",
        context: EnhanceContext = EnhanceContext.NONE
    ): EnhanceReply = withContext(Dispatchers.IO) {
        val text = Sys021TextSanitizer.sanitize(cleanPrompt).cleanText
        Sys025StaticFirewall.assertSafePayload(text)
        val fields = mutableMapOf<String, Any>(
                "schema" to "osiris.ndjson-worker-req.v1",
                "mode" to "enhance",
                "intent" to intentName,
                "draft" to text,
                "prompt" to text,
                "task_id" to "ime-enhance-${receipt.monotonicNonce}",
                "intent_digest_sha256" to receipt.eventHash,
                "action_fingerprint" to receipt.eventHash,
                "signature_ed25519" to receipt.signatureEd25519Hex,
                "signer_pubkey_ed25519" to receipt.signerPubKeyHex,
                "timestamp_ns" to receipt.timestampNs,
                "monotonic_nonce" to receipt.monotonicNonce,
                "preset" to preset
        )
        if (instruction.isNotBlank()) fields["instruction"] = instruction
        if (context.items.isNotEmpty()) {
            fields["context"] = context.items.map { item ->
                val clean = Sys021TextSanitizer.sanitize(item.text).cleanText
                Sys025StaticFirewall.assertSafePayload(clean)
                mapOf("label" to item.label, "text" to clean)
            }
        }
        val reply = postBeta8790Enhance(Rfc8785Jcs.canonicalize(fields))
        reply.copy(text = Sys021TextSanitizer.sanitize(reply.text).cleanText)
    }

    suspend fun dispatchBeta8790BoundedAdvance(
        seedPrompt: String,
        requestedSteps: Int = 1,
        mintStepReceipt: (stepText: String) -> Sys021EvidenceReceipt
    ): List<AdvanceStepResult> = withContext(Dispatchers.IO) {
        val boundedSteps = requestedSteps.coerceIn(1, MAX_ADVANCE_ITERATIONS)
        val results = mutableListOf<AdvanceStepResult>()

        withTimeout(ADVANCE_TIMEOUT_MS) {
            var currentText = Sys021TextSanitizer.sanitize(seedPrompt).cleanText
            for (k in 1..boundedSteps) {
                Sys025StaticFirewall.assertSafePayload(currentText)
                val disposition = CapabilityGapAnalyzer.analyzeCandidate(
                    cleanText = currentText,
                    iteration = k,
                    maxIterations = MAX_ADVANCE_ITERATIONS
                )
                if (disposition != GapDisposition.READY) {
                    results += AdvanceStepResult(
                        iteration = k,
                        disposition = disposition,
                        proposedText = currentText,
                        actionFingerprint = ""
                    )
                    break
                }

                val stepReceipt = mintStepReceipt(currentText)
                val payload = Rfc8785Jcs.canonicalize(
                    mapOf(
                        "schema" to "osiris.ndjson-worker-req.v1",
                        "mode" to "advance",
                        "iteration" to k,
                        "max_iterations" to boundedSteps,
                        "draft" to currentText,
                        "prompt" to currentText,
                        "task_id" to "ime-advance-${stepReceipt.monotonicNonce}",
                        "intent_digest_sha256" to stepReceipt.eventHash,
                        "action_fingerprint" to stepReceipt.eventHash,
                        "signature_ed25519" to stepReceipt.signatureEd25519Hex,
                        "signer_pubkey_ed25519" to stepReceipt.signerPubKeyHex,
                        "timestamp_ns" to stepReceipt.timestampNs,
                        "monotonic_nonce" to stepReceipt.monotonicNonce,
                        "preset" to "grounded_sys024"
                    )
                )
                val payloadBytes = payload.toByteArray(StandardCharsets.UTF_8)
                if (payloadBytes.size > MAX_HUD_PAYLOAD_BYTES) {
                    throw GovernancePolicyException(413, "capsule exceeds 64 KiB cap")
                }

                val result = postBeta8790EnhanceBytes(payloadBytes)
                val resp = runCatching { BETA_JSON.decodeFromString<BetaWorkerResponse>(result.body) }.getOrNull()
                    ?: throw GovernancePolicyException(502, "Non-JSON reply from β:8790 (HTTP ${result.statusCode})")
                val remoteOk = resp.ok
                val remoteError = resp.error.orEmpty()
                val nextProposed = Sys021TextSanitizer.sanitize(
                    resp.output_text ?: currentText
                ).cleanText

                val remoteDisp = if (result.statusCode == 200 && remoteOk) {
                    GapDisposition.READY
                } else {
                    GapDisposition.BLOCKED
                }

                results += AdvanceStepResult(
                    iteration = k,
                    disposition = remoteDisp,
                    proposedText = if (remoteDisp == GapDisposition.READY) nextProposed else currentText,
                    actionFingerprint = stepReceipt.eventHash
                )
                if (remoteDisp != GapDisposition.READY) {
                    if (remoteError.isNotBlank()) {
                        throw GovernancePolicyException(
                            result.statusCode.coerceIn(400, 599),
                            if (remoteError == BetaRefusal.UNPINNED) {
                                BetaRefusal.explain(result.statusCode, result.body, clientShortCode)
                            } else {
                                "β:8790 refused advance: $remoteError"
                            }
                        )
                    }
                    break
                }
                currentText = nextProposed
            }
        }
        results
    }

    private fun postBeta8790Enhance(payloadJson: String): EnhanceReply {
        val bytes = payloadJson.toByteArray(StandardCharsets.UTF_8)
        val result = postBeta8790EnhanceBytes(bytes)
        if (result.statusCode !in 200..299) {
            throw GovernancePolicyException(
                result.statusCode.coerceIn(400, 599),
                BetaRefusal.explain(result.statusCode, result.body, clientShortCode)
            )
        }
        val resp = runCatching { BETA_JSON.decodeFromString<BetaWorkerResponse>(result.body) }.getOrNull()
            ?: throw GovernancePolicyException(502, "Non-JSON reply from β:8790")
        if (!resp.ok) {
            throw GovernancePolicyException(
                422,
                "β:8790 enhance refused: ${resp.error ?: "unknown"}"
            )
        }
        return EnhanceReply(resp.output_text.orEmpty(), resp.context_items_used)
    }

    private fun postBeta8790EnhanceBytes(payloadBytes: ByteArray): LoopbackHttpResult =
        postBeta8790("/v1/enhance", payloadBytes, 60_000)

    /**
     * ACT-10: governed engineering-task execution on Node Beta (`/v1/cli/execute`).
     * Caller MUST have passed the explicit authorization transition first
     * (HorusTaskLifecycle: QUEUED only from AWAITING_AUTHORIZATION).
     */
    suspend fun dispatchBeta8790TaskExecute(
        command: String,
        receipt: Sys021EvidenceReceipt
    ): BetaWorkerResponse = withContext(Dispatchers.IO) {
        val t0 = System.nanoTime()
        val text = Sys021TextSanitizer.sanitize(command).cleanText
        Sys025StaticFirewall.assertSafePayload(text)
        val payload = Rfc8785Jcs.canonicalize(
            mapOf(
                "schema" to "osiris.ndjson-worker-req.v1",
                "mode" to "execute",
                "command" to text,
                "task_id" to "ime-task-${receipt.monotonicNonce}",
                "intent_digest_sha256" to receipt.eventHash,
                "action_fingerprint" to receipt.eventHash,
                "signature_ed25519" to receipt.signatureEd25519Hex,
                "signer_pubkey_ed25519" to receipt.signerPubKeyHex,
                "timestamp_ns" to receipt.timestampNs,
                "monotonic_nonce" to receipt.monotonicNonce,
                "preset" to "grounded_sys024"
            )
        )
        val payloadBytes = payload.toByteArray(StandardCharsets.UTF_8)
        if (payloadBytes.size > MAX_HUD_PAYLOAD_BYTES) {
            throw GovernancePolicyException(413, "capsule exceeds 64 KiB cap")
        }
        val t1 = System.nanoTime()
        val result = postBeta8790("/v1/cli/execute", payloadBytes, 120_000)
        val t2 = System.nanoTime()
        lastDispatchTiming = DispatchTiming(
            payloadBuildMs = (t1 - t0) / 1_000_000,
            signTransportMs = (t2 - t1) / 1_000_000,
            totalMs = (t2 - t0) / 1_000_000
        )
        runCatching { BETA_JSON.decodeFromString<BetaWorkerResponse>(result.body) }.getOrNull()
            ?: throw GovernancePolicyException(502, "Non-JSON reply from β:8790 (HTTP ${result.statusCode})")
    }

    /**
     * USB `adb reverse` loopback first (short connect timeout), then Node Beta's Tailscale
     * address over WireGuard when the cable is out or the phone is on cellular. Only a
     * connect failure fails over; a request that reached the worker is never re-sent.
     */
    private fun postBeta8790(path: String, payloadBytes: ByteArray, readTimeoutMs: Int): LoopbackHttpResult {
        val loopbackUrl = "http://$LOOPBACK_HOST:$PORT_NODE_BETA_WORKER$path"
        val tailnetUrl = "http://${BetaClientRequestSigner.BETA_TAILNET_HOST}:$PORT_NODE_BETA_WORKER$path"
        return try {
            betaPoster.postJson(loopbackUrl, payloadBytes, LOOPBACK_CONNECT_TIMEOUT_MS, readTimeoutMs)
        } catch (e: java.net.ConnectException) {
            betaPoster.postJson(tailnetUrl, payloadBytes, TAILNET_CONNECT_TIMEOUT_MS, readTimeoutMs)
        } catch (e: java.net.SocketTimeoutException) {
            if (e.message?.contains("connect", ignoreCase = true) != true) throw e
            betaPoster.postJson(tailnetUrl, payloadBytes, TAILNET_CONNECT_TIMEOUT_MS, readTimeoutMs)
        }
    }

    private fun checkHttp200(urlString: String): Boolean = try {
        val conn = (URL(urlString).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 700
            readTimeout = 700
        }
        val ok = conn.responseCode == 200
        conn.disconnect()
        ok
    } catch (_: Exception) {
        false
    }

    private fun probeTcp(host: String, port: Int, timeoutMs: Int): Throwable? = try {
        Socket().use { s ->
            s.connect(InetSocketAddress(InetAddress.getByName(host), port), timeoutMs)
            null
        }
    } catch (e: Exception) {
        e
    }

    /** Returns null when something accepts on [port], else the connect error. */
    private fun probeTcpLoopback(port: Int): Throwable? = try {
        Socket().use { s ->
            s.connect(InetSocketAddress(InetAddress.getByName(LOOPBACK_HOST), port), 450)
            null
        }
    } catch (e: Exception) {
        e
    }
}
