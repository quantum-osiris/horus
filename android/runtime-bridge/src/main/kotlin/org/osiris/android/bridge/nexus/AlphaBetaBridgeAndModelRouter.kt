package org.osiris.android.bridge.nexus

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.osiris.android.sdk.CapabilityCryptoSigner
import org.osiris.android.sdk.CapabilityGrant
import org.osiris.android.sdk.OsirisContractException
import org.osiris.android.sdk.OsirisErrorCode
import java.io.BufferedReader
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.concurrent.ConcurrentHashMap
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

// ---------------------------------------------------------------------------
// 1. Authenticated, Capability-Scoped Alpha <-> Beta Bridge (Requirement 6)
// ---------------------------------------------------------------------------

@Serializable
data class AuthenticatedBridgeEnvelope(
    val protocolVersion: String = PROTOCOL_VERSION,
    val messageIdUuidV7: String,
    val sourceNode: String,
    val targetNode: String,
    val taskId: String,
    val grantId: String,
    val operation: String,
    val timestampEpochMs: Long,
    val payloadJson: String,
    val payloadSha256: String,
    val signatureHeader: String
) {
    companion object {
        const val PROTOCOL_VERSION = "osiris.bridge.v1"
    }
}

@Serializable
data class BridgeAckReceipt(
    val ok: Boolean,
    val executionId: String,
    val requestMessageId: String,
    val requestPayloadSha256: String,
    val responderNode: String,
    val timestampEpochMs: Long,
    val replySignature: String
)

/**
 * Bounded timestamp + nonce replay guard (300s window) preventing duplicate execution
 * of captured loopback or tunnel frames.
 */
class ReplayWindowGuard(
    private val maxDriftMillis: Long = 300_000L
) {
    private val seenNonces = ConcurrentHashMap<String, Long>()

    fun verifyAndRecord(messageId: String, timestampEpochMs: Long, nowEpochMs: Long = System.currentTimeMillis()) {
        val drift = kotlin.math.abs(nowEpochMs - timestampEpochMs)
        if (drift > maxDriftMillis) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_AUTH_UNAUTHORIZED,
                "Bridge frame timestamp drift ${drift}ms exceeds ${maxDriftMillis}ms window"
            )
        }
        seenNonces.entries.removeIf { (_, ts) -> (nowEpochMs - ts) > maxDriftMillis }
        val existing = seenNonces.putIfAbsent(messageId, timestampEpochMs)
        if (existing != null) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_AUTH_UNAUTHORIZED,
                "Replay detected for bridge messageId '$messageId'"
            )
        }
    }
}

/**
 * Cryptographic signing & verification compatible with `ImeBridgeProtocol` (`v1=<hmac-sha256>`)
 * plus RFC 9562 UUIDv7 monotonic message IDs.
 */
object AlphaBetaBridgeProtocol {

    private val rng = SecureRandom()

    fun generateUuidV7(nowEpochMs: Long = System.currentTimeMillis()): String {
        val rand = ByteArray(10).also { rng.nextBytes(it) }
        val bytes = ByteArray(16)
        bytes[0] = ((nowEpochMs ushr 40) and 0xFF).toByte()
        bytes[1] = ((nowEpochMs ushr 32) and 0xFF).toByte()
        bytes[2] = ((nowEpochMs ushr 24) and 0xFF).toByte()
        bytes[3] = ((nowEpochMs ushr 16) and 0xFF).toByte()
        bytes[4] = ((nowEpochMs ushr 8) and 0xFF).toByte()
        bytes[5] = (nowEpochMs and 0xFF).toByte()
        bytes[6] = ((0x70) or (rand[0].toInt() and 0x0F)).toByte()
        bytes[7] = rand[1]
        bytes[8] = ((0x80) or (rand[2].toInt() and 0x3F)).toByte()
        for (i in 0..6) bytes[9 + i] = rand[3 + i]
        val hex = bytes.joinToString("") { "%02x".format(it) }
        return "${hex.substring(0, 8)}-${hex.substring(8, 12)}-${hex.substring(12, 16)}-${hex.substring(16, 20)}-${hex.substring(20, 32)}"
    }

    fun signHttpFrame(
        sharedSecret: ByteArray,
        method: String,
        path: String,
        timestampEpochMs: Long,
        grantId: String,
        payloadBytes: ByteArray
    ): String {
        val bodyHash = CapabilityCryptoSigner.sha256Hex(payloadBytes)
        val canonical = "${method.uppercase()}\n$path\n$timestampEpochMs\n$grantId\n$bodyHash"
        return "v1=" + hmacSha256Hex(sharedSecret, canonical.toByteArray(StandardCharsets.UTF_8))
    }

    fun verifyHttpFrame(
        sharedSecret: ByteArray,
        method: String,
        path: String,
        timestampEpochMs: Long,
        grantId: String,
        payloadBytes: ByteArray,
        signatureHeader: String?
    ): Boolean {
        if (signatureHeader.isNullOrBlank() || !signatureHeader.startsWith("v1=")) return false
        val expected = signHttpFrame(sharedSecret, method, path, timestampEpochMs, grantId, payloadBytes)
        return MessageDigest.isEqual(
            expected.toByteArray(StandardCharsets.UTF_8),
            signatureHeader.toByteArray(StandardCharsets.UTF_8)
        )
    }

    fun buildSignedEnvelope(
        sharedSecret: ByteArray,
        sourceNode: String,
        targetNode: String,
        operation: String,
        path: String,
        payloadJson: String,
        grant: CapabilityGrant,
        nowEpochMs: Long = System.currentTimeMillis()
    ): AuthenticatedBridgeEnvelope {
        if (grant.revoked) {
            throw OsirisContractException(OsirisErrorCode.ERR_CAPABILITY_REVOKED, "Grant '${grant.grantId}' is revoked")
        }
        if (nowEpochMs > grant.expiresAtEpochMs) {
            throw OsirisContractException(OsirisErrorCode.ERR_CAPABILITY_EXPIRED, "Grant '${grant.grantId}' expired")
        }
        val payloadBytes = payloadJson.toByteArray(StandardCharsets.UTF_8)
        val payloadSha = CapabilityCryptoSigner.sha256Hex(payloadBytes)
        val sig = signHttpFrame(sharedSecret, "POST", path, nowEpochMs, grant.grantId, payloadBytes)
        return AuthenticatedBridgeEnvelope(
            messageIdUuidV7 = generateUuidV7(nowEpochMs),
            sourceNode = sourceNode,
            targetNode = targetNode,
            taskId = grant.taskId,
            grantId = grant.grantId,
            operation = operation,
            timestampEpochMs = nowEpochMs,
            payloadJson = payloadJson,
            payloadSha256 = payloadSha,
            signatureHeader = sig
        )
    }

    private fun hmacSha256Hex(key: ByteArray, data: ByteArray): String {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(key, "HmacSHA256"))
        return mac.doFinal(data).joinToString("") { "%02x".format(it) }
    }
}

// ---------------------------------------------------------------------------
// 2. Dynamic Local & Remote Model Discovery and Routing (Requirement 7)
// ---------------------------------------------------------------------------

@Serializable
enum class WorkloadKind {
    INTENT_CLASSIFICATION,
    OFFLINE_MOBILE_ASSIST,
    SOFTWARE_ENGINEERING,
    ARCHITECTURE_REASONING,
    INDEPENDENT_L5_CRITIC
}

@Serializable
data class DiscoveredOllamaModel(
    val name: String,
    val substrateNode: String,
    val endpointBaseUrl: String,
    val sizeBytes: Long,
    val estimatedParamsBillions: Double
)

@Serializable
data class ModelRouteDecision(
    val workload: WorkloadKind,
    val selectedModel: DiscoveredOllamaModel,
    val fallbackUsed: Boolean,
    val sequentialSingleModelCritic: Boolean = false,
    val rationale: String
)

fun interface OllamaTagsFetcher {
    fun fetchTagsJson(endpointBaseUrl: String, timeoutMs: Int): String?
}

object LiveHttpOllamaTagsFetcher : OllamaTagsFetcher {
    override fun fetchTagsJson(endpointBaseUrl: String, timeoutMs: Int): String? {
        return try {
            val url = URL("${endpointBaseUrl.trimEnd('/')}/api/tags")
            val conn = (url.openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
            }
            if (conn.responseCode != 200) return null
            BufferedReader(InputStreamReader(conn.inputStream, StandardCharsets.UTF_8)).use { it.readText() }
        } catch (_: Exception) {
            null
        }
    }
}

/**
 * Dynamic Model Discovery & Substrate Router across:
 * - Node Alpha local Ollama (`http://127.0.0.1:11434`, ARM64 edge, 0.5B-3B Q4 budget)
 * - Node Beta GPU Ollama (`http://127.0.0.1:11435` reverse tunnel -> RTX 5070 Ti 12 GiB VRAM, 7B-14B Q4 budget)
 *
 * Invariants:
 * - Discovers models from live `/api/tags` responses; never fabricates uninstalled models.
 * - When `pinnedModel` is specified, NEVER silently substitutes another model.
 */
class DynamicModelRouter(
    private val alphaEndpoint: String = "http://127.0.0.1:11434",
    private val betaTunnelEndpoint: String = "http://127.0.0.1:11435",
    private val tagsFetcher: OllamaTagsFetcher = LiveHttpOllamaTagsFetcher
) {
    private val json = Json { ignoreUnknownKeys = true }

    fun parseTagsResponse(rawJson: String, substrateNode: String, endpointUrl: String): List<DiscoveredOllamaModel> {
        val root = json.parseToJsonElement(rawJson).jsonObject
        val modelsArr = root["models"]?.jsonArray ?: return emptyList()
        return modelsArr.mapNotNull { el ->
            val obj = el.jsonObject
            val name = obj["name"]?.jsonPrimitive?.content ?: return@mapNotNull null
            val sizeBytes = obj["size"]?.jsonPrimitive?.content?.toLongOrNull() ?: 0L
            DiscoveredOllamaModel(
                name = name,
                substrateNode = substrateNode,
                endpointBaseUrl = endpointUrl,
                sizeBytes = sizeBytes,
                estimatedParamsBillions = inferParamBillions(name, sizeBytes)
            )
        }
    }

    fun discoverAllAvailable(timeoutMs: Int = 800): List<DiscoveredOllamaModel> {
        val results = mutableListOf<DiscoveredOllamaModel>()
        tagsFetcher.fetchTagsJson(alphaEndpoint, timeoutMs)?.let { raw ->
            results.addAll(parseTagsResponse(raw, "node_alpha", alphaEndpoint))
        }
        tagsFetcher.fetchTagsJson(betaTunnelEndpoint, timeoutMs)?.let { raw ->
            results.addAll(parseTagsResponse(raw, "node_beta", betaTunnelEndpoint))
        }
        return results
    }

    fun route(
        workload: WorkloadKind,
        discovered: List<DiscoveredOllamaModel>,
        pinnedModel: String? = null,
        generatorModelUsed: String? = null,
        alphaAvailableRamMb: Long = 4096L
    ): ModelRouteDecision {
        if (discovered.isEmpty()) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_EXECUTION_TIMEOUT,
                "No reachable Ollama models discovered on Node Alpha ($alphaEndpoint) or Node Beta ($betaTunnelEndpoint)"
            )
        }

        // Strict non-substitution when caller pins a model
        if (!pinnedModel.isNullOrBlank()) {
            val exact = discovered.firstOrNull { it.name == pinnedModel }
                ?: throw OsirisContractException(
                    OsirisErrorCode.ERR_CAPABILITY_SCOPE_VIOLATION,
                    "Pinned model '$pinnedModel' is not installed on any reachable node; refusing silent substitution"
                )
            if (exact.substrateNode == "node_alpha" && exact.estimatedParamsBillions >= 7.0 && alphaAvailableRamMb < 5120L) {
                throw OsirisContractException(
                    OsirisErrorCode.ERR_CAPABILITY_SCOPE_VIOLATION,
                    "Pinned 7B+ model '${exact.name}' blocked on Node Alpha due to RAM guard (${alphaAvailableRamMb}MB < 5120MB)"
                )
            }
            return ModelRouteDecision(
                workload = workload,
                selectedModel = exact,
                fallbackUsed = false,
                rationale = "Matched explicitly pinned model '${exact.name}' on ${exact.substrateNode}"
            )
        }

        val alphaSafe = discovered.filter {
            it.substrateNode == "node_alpha" &&
                (it.estimatedParamsBillions < 7.0 || alphaAvailableRamMb >= 5120L)
        }
        val betaModels = discovered.filter { it.substrateNode == "node_beta" }

        return when (workload) {
            WorkloadKind.INTENT_CLASSIFICATION,
            WorkloadKind.OFFLINE_MOBILE_ASSIST -> {
                val localPick = alphaSafe.minByOrNull { it.estimatedParamsBillions }
                if (localPick != null) {
                    ModelRouteDecision(workload, localPick, fallbackUsed = false, rationale = "Edge-first Alpha local model")
                } else {
                    val betaFallback = betaModels.first()
                    ModelRouteDecision(workload, betaFallback, fallbackUsed = true, rationale = "Alpha model absent; routed over Beta tunnel")
                }
            }

            WorkloadKind.SOFTWARE_ENGINEERING,
            WorkloadKind.ARCHITECTURE_REASONING -> {
                val preferredBeta = betaModels.firstOrNull { it.name.contains("coder", ignoreCase = true) }
                    ?: betaModels.maxByOrNull { it.estimatedParamsBillions }
                if (preferredBeta != null) {
                    ModelRouteDecision(workload, preferredBeta, fallbackUsed = false, rationale = "Node Beta RTX 5070 Ti GPU primary route")
                } else {
                    val edgeFallback = alphaSafe.maxByOrNull { it.estimatedParamsBillions }
                        ?: throw OsirisContractException(
                            OsirisErrorCode.ERR_CAPABILITY_SCOPE_VIOLATION,
                            "Beta unreachable and no RAM-safe Alpha model available"
                        )
                    ModelRouteDecision(workload, edgeFallback, fallbackUsed = true, rationale = "Offline fallback to Node Alpha edge model")
                }
            }

            WorkloadKind.INDEPENDENT_L5_CRITIC -> {
                val pool = betaModels + alphaSafe
                val distinct = pool.firstOrNull { it.name != generatorModelUsed }
                if (distinct != null) {
                    ModelRouteDecision(
                        workload = workload,
                        selectedModel = distinct,
                        fallbackUsed = false,
                        sequentialSingleModelCritic = false,
                        rationale = "Selected independent critic '${distinct.name}' != generator '$generatorModelUsed'"
                    )
                } else {
                    val single = pool.first()
                    ModelRouteDecision(
                        workload = workload,
                        selectedModel = single,
                        fallbackUsed = true,
                        sequentialSingleModelCritic = true,
                        rationale = "Single model installed; sequential isolated critic invocation recorded"
                    )
                }
            }
        }
    }

    private fun inferParamBillions(name: String, sizeBytes: Long): Double {
        val m = Regex("""(\d+(?:\.\d+)?)b""", RegexOption.IGNORE_CASE).find(name)
        if (m != null) {
            return m.groupValues[1].toDoubleOrNull() ?: 3.0
        }
        if (sizeBytes > 0L) {
            return (sizeBytes.toDouble() / 650_000_000.0).coerceAtLeast(0.5)
        }
        return 3.0
    }
}
