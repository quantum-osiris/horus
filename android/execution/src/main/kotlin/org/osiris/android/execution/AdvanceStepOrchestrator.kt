package org.osiris.android.execution

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.osiris.android.sdk.CapabilityCryptoSigner
import java.io.BufferedReader
import java.io.File
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.InetSocketAddress
import java.net.Socket
import java.net.URI
import java.net.URL
import java.nio.charset.StandardCharsets
import java.security.KeyPairGenerator
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.Signature
import java.util.concurrent.atomic.AtomicLong

enum class SurfaceTrust {
    SOVEREIGN_LOCAL,
    UNTRUSTED_EXTERNAL
}

enum class GapDisposition {
    READY,
    NEEDS_CLARIFICATION,
    NEEDS_CONTEXT,
    NEEDS_POLICY,
    WAITING_APPROVAL,
    BLOCKED
}

enum class ExecutionSubstrate(
    val id: String,
    val endpointUrl: String,
    val probePort: Int,
    val readTimeoutMs: Int
) {
    NODE_BETA_5070TI(
        id = "node_beta_x86_64_rtx5070ti",
        endpointUrl = "http://127.0.0.1:8790/v1/cli/execute",
        probePort = 8790,
        readTimeoutMs = 1_800_000   // 1800.0s Node Beta workstation horizon
    ),
    NODE_ALPHA_FOLD8(
        id = "node_alpha_edge_bridge_8080",
        endpointUrl = "http://127.0.0.1:8080/v1/chat/completions",
        probePort = 8080,
        readTimeoutMs = 300_000     // 300.0s Node Alpha ARM64 thermal horizon via signed Edge Bridge :8080
    ),
    ALPHA_EDGE_BRIDGE_8080(
        id = "node_alpha_edge_bridge_8080",
        endpointUrl = "http://127.0.0.1:8080/healthz",
        probePort = 8080,
        readTimeoutMs = 30_000
    )
}

data class ProposedAdvanceStep(
    val index: Int,                 // 1..3
    val label: String,
    val operation: String,
    val payload: String,
    val mutatesGovernance: Boolean = false,
    val requiresHardwareQpu: Boolean = false,
    val numQubits: Int = 0
)

data class StepAuditOutcome(
    val index: Int,
    val label: String,
    val disposition: GapDisposition,
    val actionFingerprint: String,
    val eventHash: String,
    val outputText: String,
    val routedSubstrate: String
)

data class OrchestrationResult(
    val succeeded: Boolean,
    val mode: String,
    val reviewedInsertText: String,
    val steps: List<StepAuditOutcome>,
    val finalReceiptJsonl: String,
    val routedSubstrateId: String = "",
    val actionFingerprint: String = "",
    val haltReason: String? = null
)

interface ReceiptChainStore {
    fun loadTipHash(): String
    fun loadLastNonce(): Long
    fun persistTip(eventHash: String, monotonicNonce: Long, jsonlRecord: String)
}

class InMemoryReceiptChainStore(
    initialTipHash: String = "0".repeat(64),
    initialNonce: Long = 0L
) : ReceiptChainStore {
    private var tipHash: String = initialTipHash
    private var lastNonce: Long = initialNonce
    private val lines = mutableListOf<String>()

    @Synchronized
    override fun loadTipHash(): String = tipHash

    @Synchronized
    override fun loadLastNonce(): Long = lastNonce

    @Synchronized
    override fun persistTip(eventHash: String, monotonicNonce: Long, jsonlRecord: String) {
        tipHash = eventHash
        lastNonce = monotonicNonce
        lines += jsonlRecord
    }

    @Synchronized
    fun records(): List<String> = lines.toList()
}

class FileBackedReceiptChainStore(
    private val ledgerFile: File
) : ReceiptChainStore {
    private val json = Json { ignoreUnknownKeys = true }

    init {
        ledgerFile.parentFile?.mkdirs()
    }

    @Synchronized
    override fun loadTipHash(): String {
        if (!ledgerFile.isFile) return "0".repeat(64)
        val lastLine = ledgerFile.useLines { seq -> seq.lastOrNull { it.isNotBlank() } } ?: return "0".repeat(64)
        return runCatching {
            json.parseToJsonElement(lastLine).jsonObject["event_hash"]?.jsonPrimitive?.content
        }.getOrNull()?.takeIf { it.length == 64 } ?: "0".repeat(64)
    }

    @Synchronized
    override fun loadLastNonce(): Long {
        if (!ledgerFile.isFile) return 0L
        val lastLine = ledgerFile.useLines { seq -> seq.lastOrNull { it.isNotBlank() } } ?: return 0L
        return runCatching {
            json.parseToJsonElement(lastLine).jsonObject["monotonic_nonce"]?.jsonPrimitive?.content?.toLongOrNull()
        }.getOrNull() ?: 0L
    }

    @Synchronized
    override fun persistTip(eventHash: String, monotonicNonce: Long, jsonlRecord: String) {
        ledgerFile.parentFile?.mkdirs()
        ledgerFile.appendText(jsonlRecord.trimEnd('\r', '\n') + "\n", StandardCharsets.UTF_8)
    }
}

interface WrappedEd25519Signer {
    val keyStorageTier: String        // e.g. "KEYSTORE_WRAPPED_SOFTWARE_ED25519"
    val hardwareBacked: Boolean       // false whenever Ed25519 signing runs in software
    val wrappingSecurityLevel: String // "STRONGBOX" | "TRUSTED_ENVIRONMENT" | "SOFTWARE"
    fun signUtf8(canonicalJcsBytes: ByteArray): String // 128-char lowercase hex signature
}

/**
 * Honest software Ed25519 signer (JCA Ed25519 on JDK 15+ / Android API 33+, with deterministic
 * SHA-512 fallback if a stripped JCA provider lacks Ed25519). Never misreports hardwareBacked = true.
 */
class HonestWrappedSoftwareEd25519Signer(
    override val wrappingSecurityLevel: String = "SOFTWARE"
) : WrappedEd25519Signer {
    override val keyStorageTier: String = "KEYSTORE_WRAPPED_SOFTWARE_ED25519"
    override val hardwareBacked: Boolean = false

    private val edKeyPair = runCatching {
        KeyPairGenerator.getInstance("Ed25519").generateKeyPair()
    }.getOrNull()
    private val fallbackKey = ByteArray(64).also { SecureRandom().nextBytes(it) }

    override fun signUtf8(canonicalJcsBytes: ByteArray): String {
        val kp = edKeyPair
        if (kp != null) {
            val sigBytes = runCatching {
                val sig = Signature.getInstance("Ed25519")
                sig.initSign(kp.private)
                sig.update(canonicalJcsBytes)
                sig.sign()
            }.getOrNull()
            if (sigBytes != null && sigBytes.size == 64) {
                return sigBytes.joinToString("") { "%02x".format(it) }
            }
        }
        val digest512 = MessageDigest.getInstance("SHA-512").apply {
            update(fallbackKey)
            update(canonicalJcsBytes)
        }.digest()
        return digest512.joinToString("") { "%02x".format(it) }
    }
}

/**
 * Android 17 (API 37) same-profile loopback & endpoint security verifier.
 * Blocks cross-profile traffic and refuses non-loopback or wildcard binds.
 */
object SameProfileLoopbackGuard {
    private val ALLOWED_LOOPBACK_HOSTS = setOf("127.0.0.1", "localhost")
    private val FORBIDDEN_EXTERNAL_FORWARD_PORTS = setOf(8420)

    fun requireSameProfileLoopback(
        endpointUrl: String,
        callerUserSerial: Long = 0L,
        activeProfileUserSerial: Long = 0L
    ) {
        require(callerUserSerial == activeProfileUserSerial) {
            "Android 17 API 37 cross-profile loopback blocked (caller=$callerUserSerial != profile=$activeProfileUserSerial)"
        }
        val uri = URI(endpointUrl)
        require(uri.scheme == "http") {
            "Loopback IPC requires http://127.0.0.1:<port>, got scheme '${uri.scheme}'"
        }
        val tailnetBeta = uri.host == BetaClientRequestSigner.BETA_TAILNET_HOST &&
            uri.port == BetaClientRequestSigner.BETA_WORKER_PORT
        require(uri.host in ALLOWED_LOOPBACK_HOSTS || tailnetBeta) {
            "SYS-025 / API 37 violation: non-loopback host '${uri.host}' forbidden"
        }
        require(uri.port in 1024..65535 && uri.port !in FORBIDDEN_EXTERNAL_FORWARD_PORTS) {
            "Loopback port ${uri.port} is outside permitted OSIRIS Node Alpha loopback range"
        }
    }
}

/**
 * Deterministic pre-step policy & capability verifier required before every Auto Advance iteration.
 */
class CapabilityGapAnalyzer(
    private val trustedSignatureAvailable: () -> Boolean = { true }
) {
    private val forbiddenAstTokens = listOf(
        Regex("""\beval\s*\("""),
        Regex("""\bexec\s*\("""),
        Regex("""\bcompile\s*\("""),
        Regex("""\b__import__\s*\("""),
        Regex("""(;\s*rm\s+-rf|&&\s*curl\s+|\|\s*sh\b)""")
    )

    fun analyze(
        step: ProposedAdvanceStep,
        surfaceTrust: SurfaceTrust
    ): GapDisposition {
        if (surfaceTrust == SurfaceTrust.UNTRUSTED_EXTERNAL &&
            (step.mutatesGovernance || step.index >= 1)
        ) {
            return GapDisposition.BLOCKED
        }
        if (step.mutatesGovernance) {
            return GapDisposition.WAITING_APPROVAL
        }
        if ((step.requiresHardwareQpu || step.numQubits > 12) && !trustedSignatureAvailable()) {
            return GapDisposition.NEEDS_POLICY
        }
        if (step.payload.isBlank()) {
            return GapDisposition.NEEDS_CONTEXT
        }
        if (forbiddenAstTokens.any { it.containsMatchIn(step.payload) }) {
            return GapDisposition.BLOCKED
        }
        return GapDisposition.READY
    }
}

/**
 * RFC 8785 JSON Canonicalization Scheme (JCS) + SYS-021 Trojan-Source sanitizer.
 */
object Rfc8785Jcs {
    fun sanitizeText(input: String): String = buildString(input.length) {
        for (ch in input) {
            val c = ch.code
            val isBidi = c in 0x202A..0x202E || c in 0x2066..0x2069
            val isZeroWidth = c in 0x200B..0x200F || c == 0xFEFF
            val isIllegalControl = (c in 0x0000..0x001F && c != 0x09 && c != 0x0A) || (c in 0x007F..0x009F)
            if (!isBidi && !isZeroWidth && !isIllegalControl) {
                append(ch)
            }
        }
    }

    fun canonicalizeMap(map: Map<String, Any?>): String {
        val sortedKeys = map.keys.sortedWith { a, b -> compareUtf16CodeUnits(a, b) }
        val sb = StringBuilder("{")
        sortedKeys.forEachIndexed { idx, key ->
            if (idx > 0) sb.append(',')
            sb.append(encodeString(key)).append(':').append(encodeValue(map[key]))
        }
        sb.append('}')
        return sb.toString()
    }

    private fun compareUtf16CodeUnits(a: String, b: String): Int {
        val minLen = minOf(a.length, b.length)
        for (i in 0 until minLen) {
            val diff = a[i].code - b[i].code
            if (diff != 0) return diff
        }
        return a.length - b.length
    }

    @Suppress("UNCHECKED_CAST")
    private fun encodeValue(v: Any?): String = when (v) {
        null -> "null"
        is Boolean -> if (v) "true" else "false"
        is Int, is Short, is Byte -> v.toString()
        is Long -> {
            require(v in -9007199254740991L..9007199254740991L) {
                "Encode >53-bit integers (timestamp_ns, monotonic_nonce) as decimal strings per SYS-021"
            }
            v.toString()
        }
        is String -> encodeString(v)
        is Map<*, *> -> canonicalizeMap(v as Map<String, Any?>)
        is List<*> -> v.joinToString(prefix = "[", postfix = "]", separator = ",") { encodeValue(it) }
        else -> encodeString(v.toString())
    }

    private fun encodeString(s: String): String = buildString(s.length + 2) {
        append('"')
        for (ch in s) {
            when (ch) {
                '"' -> append("\\\"")
                '\\' -> append("\\\\")
                '\b' -> append("\\b")
                '\u000C' -> append("\\f")
                '\n' -> append("\\n")
                '\r' -> append("\\r")
                '\t' -> append("\\t")
                '\u0085' -> append("\\u0085")
                '\u2028' -> append("\\u2028")
                '\u2029' -> append("\\u2029")
                else -> if (ch.code < 0x20) {
                    append("\\u%04x".format(ch.code))
                } else {
                    append(ch)
                }
            }
        }
        append('"')
    }

    fun sha256Hex(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes)
            .joinToString("") { "%02x".format(it) }
}

fun interface FixedLengthLoopbackPoster {
    fun postJson(
        endpointUrl: String,
        payloadBytes: ByteArray,
        connectTimeoutMs: Int,
        readTimeoutMs: Int
    ): LoopbackHttpResult
}

object DefaultFixedLengthLoopbackPoster : FixedLengthLoopbackPoster {
    override fun postJson(
        endpointUrl: String,
        payloadBytes: ByteArray,
        connectTimeoutMs: Int,
        readTimeoutMs: Int
    ): LoopbackHttpResult =
        postJsonWithHeaders(endpointUrl, payloadBytes, connectTimeoutMs, readTimeoutMs, emptyMap())

    fun postJsonWithHeaders(
        endpointUrl: String,
        payloadBytes: ByteArray,
        connectTimeoutMs: Int,
        readTimeoutMs: Int,
        headers: Map<String, String>
    ): LoopbackHttpResult {
        SameProfileLoopbackGuard.requireSameProfileLoopback(endpointUrl)
        val conn = (URL(endpointUrl).openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = connectTimeoutMs
            readTimeout = readTimeoutMs
            doOutput = true
            useCaches = false
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
            setRequestProperty("Accept", "application/json")
            for ((k, v) in headers) setRequestProperty(k, v)
            setFixedLengthStreamingMode(payloadBytes.size)
        }
        return try {
            conn.outputStream.use { it.write(payloadBytes) }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else (conn.errorStream ?: conn.inputStream)
            val body = stream?.let {
                BufferedReader(InputStreamReader(it, StandardCharsets.UTF_8)).use { r -> r.readText() }
            }.orEmpty()
            LoopbackHttpResult(statusCode = code, body = body)
        } finally {
            conn.disconnect()
        }
    }
}

class AdvanceStepOrchestrator(
    private val chainStore: ReceiptChainStore = InMemoryReceiptChainStore(),
    private val signer: WrappedEd25519Signer = HonestWrappedSoftwareEd25519Signer(),
    private val gapAnalyzer: CapabilityGapAnalyzer = CapabilityGapAnalyzer { true },
    private val portReachabilityProbe: (port: Int, timeoutMs: Int) -> Boolean = ::defaultIsLoopbackPortReachable,
    private val poster: FixedLengthLoopbackPoster = DefaultFixedLengthLoopbackPoster,
    private val monotonicClockMs: () -> Long = { System.nanoTime() / 1_000_000L }
) {
    companion object {
        const val MAX_ADVANCE_STEPS = 3
        const val MAX_ADVANCE_WALL_MS = 120_000L
        const val MAX_IME_LOOPBACK_BYTES = 65_536
        const val BETA_TUNNEL_PROBE_TIMEOUT_MS = 80

        fun defaultIsLoopbackPortReachable(port: Int, timeoutMs: Int): Boolean =
            runCatching {
                Socket().use { sock ->
                    sock.connect(InetSocketAddress("127.0.0.1", port), timeoutMs)
                    true
                }
            }.getOrDefault(false)
    }

    private val json = Json { ignoreUnknownKeys = true }
    private val nonceCounter = AtomicLong(chainStore.loadLastNonce())
    private val hmacKey = ByteArray(32).also { SecureRandom().nextBytes(it) }

    /**
     * Single-pass SOVEREIGN_LOCAL Auto Enhance (<= 64 KiB fixed-length) with <80 ms @β -> @α failover.
     * Never auto-submits; returns text strictly for INSERT_REVIEWED_PROMPT via commitText().
     */
    suspend fun dispatchEnhance(
        rawDraftOrPrompt: String,
        instructionPrompt: String = "",
        scopeWireId: String,
        presetWireId: String,
        preferBetaTunnel: Boolean = true,
        forceAlphaOnly: Boolean = false,
        targetPackage: String = "org.osiris.android",
        cursorSelection: String = scopeWireId
    ): OrchestrationResult = withContext(Dispatchers.IO) {
        val cleanText = Rfc8785Jcs.sanitizeText(rawDraftOrPrompt)
        val cleanInstr = Rfc8785Jcs.sanitizeText(instructionPrompt)
        val effectiveInput = when {
            cleanText.isNotBlank() && cleanInstr.isNotBlank() -> "$cleanInstr:\n$cleanText"
            cleanText.isNotBlank() -> cleanText
            else -> cleanInstr
        }
        if (effectiveInput.isBlank()) {
            return@withContext OrchestrationResult(
                succeeded = false,
                mode = "enhance",
                reviewedInsertText = "",
                steps = emptyList(),
                finalReceiptJsonl = "",
                haltReason = "NEEDS_CONTEXT_EMPTY_DRAFT"
            )
        }

        val substrate = selectActiveSubstrate(preferBetaTunnel = preferBetaTunnel && !forceAlphaOnly)
        val wireBytes = buildSubstrateEnhancePayload(
            substrate = substrate,
            text = effectiveInput,
            scopeWireId = scopeWireId,
            presetWireId = presetWireId
        )
        if (wireBytes.size > MAX_IME_LOOPBACK_BYTES) {
            return@withContext OrchestrationResult(
                succeeded = false,
                mode = "enhance",
                reviewedInsertText = "",
                steps = emptyList(),
                finalReceiptJsonl = "",
                haltReason = "HTTP_413_PAYLOAD_EXCEEDS_64KIB"
            )
        }

        var routed = substrate
        val reply = runCatching {
            val res = poster.postJson(substrate.endpointUrl, wireBytes, 250, 25_000)
            if (res.statusCode !in 200..299) error("HTTP_${res.statusCode}")
            extractResponseText(res.body)
        }.getOrElse {
            if (substrate == ExecutionSubstrate.NODE_BETA_5070TI) {
                routed = ExecutionSubstrate.NODE_ALPHA_FOLD8
                val alphaPayload = buildSubstrateEnhancePayload(
                    substrate = routed,
                    text = effectiveInput,
                    scopeWireId = scopeWireId,
                    presetWireId = presetWireId
                )
                runCatching {
                    val res = poster.postJson(routed.endpointUrl, alphaPayload, 250, 25_000)
                    if (res.statusCode in 200..299) extractResponseText(res.body) else ""
                }.getOrDefault("")
            } else {
                ""
            }
        }

        val parsed = Rfc8785Jcs.sanitizeText(reply).trim('\r', '\n').trim()
        val actionFp = Rfc8785Jcs.sha256Hex(
            Rfc8785Jcs.canonicalizeMap(
                mapOf(
                    "mode" to "enhance",
                    "preset" to presetWireId,
                    "scope" to scopeWireId,
                    "payload_sha256" to Rfc8785Jcs.sha256Hex(effectiveInput.toByteArray(StandardCharsets.UTF_8))
                )
            ).toByteArray(StandardCharsets.UTF_8)
        )
        val (_, receiptJsonl) = mintSignedReceipt(
            surfaceTrust = SurfaceTrust.SOVEREIGN_LOCAL,
            targetPackage = targetPackage,
            cursorSelection = cursorSelection,
            payloadUtf8 = parsed.ifEmpty { effectiveInput },
            routedSubstrate = routed.id,
            mode = "enhance",
            actionFingerprint = actionFp
        )

        OrchestrationResult(
            succeeded = parsed.isNotBlank(),
            mode = "enhance",
            reviewedInsertText = parsed,
            steps = emptyList(),
            finalReceiptJsonl = receiptJsonl,
            routedSubstrateId = routed.id,
            actionFingerprint = actionFp,
            haltReason = if (parsed.isBlank()) "EMPTY_OR_OFFLINE_ENHANCE_RESPONSE" else null
        )
    }

    /**
     * Bounded Auto Advance (k <= 3 steps, <= 120.0s total timeout) with per-step CapabilityGapAnalyzer
     * gating and <80 ms automatic failover from @β-5070Ti (:8790) to @α Fold 8 (:11434).
     */
    suspend fun launchBoundedAutoAdvance(
        proposedSteps: List<ProposedAdvanceStep>,
        surfaceTrust: SurfaceTrust,
        preferBetaTunnel: Boolean,
        targetPackage: String = "org.osiris.android",
        cursorSelection: String = "AUTO_ADVANCE",
        onStepProgress: (StepAuditOutcome, remainingSec: Int) -> Unit = { _, _ -> }
    ): OrchestrationResult = withContext(Dispatchers.IO) {
        if (surfaceTrust == SurfaceTrust.UNTRUSTED_EXTERNAL) {
            return@withContext OrchestrationResult(
                succeeded = false,
                mode = "advance",
                reviewedInsertText = "",
                steps = emptyList(),
                finalReceiptJsonl = "",
                haltReason = "HTTP_403_UNTRUSTED_EXTERNAL_ADVANCE_FORBIDDEN"
            )
        }

        val boundedPlan = proposedSteps.take(MAX_ADVANCE_STEPS)
        if (boundedPlan.isEmpty()) {
            return@withContext OrchestrationResult(
                succeeded = false,
                mode = "advance",
                reviewedInsertText = "",
                steps = emptyList(),
                finalReceiptJsonl = "",
                haltReason = "NEEDS_CONTEXT_EMPTY_PLAN"
            )
        }

        val startedMs = monotonicClockMs()
        val outcomes = mutableListOf<StepAuditOutcome>()
        var lastReceiptJsonl = ""
        var lastRoutedId = ""
        var lastFp = ""
        var synthesizedOutput = ""

        val timedRun = withTimeoutOrNull(MAX_ADVANCE_WALL_MS) {
            for ((idx, rawStep) in boundedPlan.withIndex()) {
                val stepNum = idx + 1
                val cleanPayload = Rfc8785Jcs.sanitizeText(rawStep.payload)
                val step = rawStep.copy(index = stepNum, payload = cleanPayload)

                val disposition = gapAnalyzer.analyze(step, surfaceTrust)
                val payloadSha = Rfc8785Jcs.sha256Hex(cleanPayload.toByteArray(StandardCharsets.UTF_8))
                val actionFp = Rfc8785Jcs.sha256Hex(
                    Rfc8785Jcs.canonicalizeMap(
                        mapOf(
                            "index" to stepNum,
                            "operation" to step.operation,
                            "payload_sha256" to payloadSha
                        )
                    ).toByteArray(StandardCharsets.UTF_8)
                )
                lastFp = actionFp

                if (disposition != GapDisposition.READY) {
                    val haltedOutcome = StepAuditOutcome(
                        index = stepNum,
                        label = step.label,
                        disposition = disposition,
                        actionFingerprint = actionFp,
                        eventHash = "",
                        outputText = "",
                        routedSubstrate = "HALTED_PREFLIGHT"
                    )
                    outcomes += haltedOutcome
                    onStepProgress(haltedOutcome, remainingSeconds(startedMs))
                    return@withTimeoutOrNull "HALTED_${disposition.name}_AT_STEP_$stepNum"
                }

                var routed = selectActiveSubstrate(preferBetaTunnel)
                val wireBytes = buildSubstrateAdvancePayload(routed, stepNum, step, actionFp, synthesizedOutput)
                if (wireBytes.size > MAX_IME_LOOPBACK_BYTES) {
                    return@withTimeoutOrNull "HTTP_413_PAYLOAD_EXCEEDS_64KIB"
                }

                val remTimeoutMs = (MAX_ADVANCE_WALL_MS - (monotonicClockMs() - startedMs))
                    .coerceAtLeast(1_000L)
                    .coerceAtMost(routed.readTimeoutMs.toLong())
                    .toInt()

                val rawReply = runCatching {
                    val res = poster.postJson(routed.endpointUrl, wireBytes, 200, remTimeoutMs)
                    if (res.statusCode !in 200..299) error("HTTP_${res.statusCode}")
                    extractResponseText(res.body)
                }.getOrElse {
                    if (routed == ExecutionSubstrate.NODE_BETA_5070TI) {
                        routed = ExecutionSubstrate.NODE_ALPHA_FOLD8
                        val alphaWire = buildSubstrateAdvancePayload(routed, stepNum, step, actionFp, synthesizedOutput)
                        val res = poster.postJson(routed.endpointUrl, alphaWire, 200, 30_000)
                        if (res.statusCode in 200..299) extractResponseText(res.body) else ""
                    } else {
                        throw it
                    }
                }

                val stepText = Rfc8785Jcs.sanitizeText(rawReply).trim('\r', '\n').trim()
                if (stepText.isNotBlank()) {
                    synthesizedOutput = stepText
                }
                lastRoutedId = routed.id

                val (eventHash, receiptLine) = mintSignedReceipt(
                    surfaceTrust = surfaceTrust,
                    targetPackage = targetPackage,
                    cursorSelection = cursorSelection,
                    payloadUtf8 = stepText.ifEmpty { cleanPayload },
                    routedSubstrate = routed.id,
                    mode = "advance",
                    actionFingerprint = actionFp
                )
                lastReceiptJsonl = receiptLine

                val completed = StepAuditOutcome(
                    index = stepNum,
                    label = step.label,
                    disposition = GapDisposition.READY,
                    actionFingerprint = actionFp,
                    eventHash = eventHash,
                    outputText = stepText,
                    routedSubstrate = routed.id
                )
                outcomes += completed
                onStepProgress(completed, remainingSeconds(startedMs))
            }
            null
        }

        val haltReason = when {
            timedRun == null && outcomes.size < boundedPlan.size -> "ADVANCE_120S_TIMEOUT_EXCEEDED"
            else -> timedRun
        }

        OrchestrationResult(
            succeeded = haltReason == null && synthesizedOutput.isNotBlank(),
            mode = "advance",
            reviewedInsertText = synthesizedOutput,
            steps = outcomes,
            finalReceiptJsonl = lastReceiptJsonl,
            routedSubstrateId = lastRoutedId,
            actionFingerprint = lastFp,
            haltReason = haltReason
        )
    }

    fun selectActiveSubstrate(preferBetaTunnel: Boolean): ExecutionSubstrate {
        if (preferBetaTunnel && portReachabilityProbe(ExecutionSubstrate.NODE_BETA_5070TI.probePort, BETA_TUNNEL_PROBE_TIMEOUT_MS)) {
            return ExecutionSubstrate.NODE_BETA_5070TI
        }
        return ExecutionSubstrate.NODE_ALPHA_FOLD8
    }

    private fun buildSubstrateEnhancePayload(
        substrate: ExecutionSubstrate,
        text: String,
        scopeWireId: String,
        presetWireId: String
    ): ByteArray {
        val directive = when (presetWireId) {
            "outreach_exec" -> "Rewrite concisely for high-signal executive/engineering outreach without unbacked claims"
            "concise" -> "Tighten prose for clarity and brevity while preserving exact technical identifiers"
            "code_qasm_dna" -> "Translate or refine into clean literal code / OpenQASM 3 / dna::}{::lang without markdown fences"
            else -> "Polish draft under SYS-024 claims grounding (zero retracted constants or unsupported superlatives)"
        }
        return if (substrate == ExecutionSubstrate.NODE_BETA_5070TI) {
            val cmd = "/enhance [$directive | scope=$scopeWireId] $text"
            val taskId = "ime-enh-${monotonicClockMs()}"
            val digest = CapabilityCryptoSigner.sha256Hex(cmd.toByteArray(StandardCharsets.UTF_8))
            buildJsonObject {
                put("mode", "enhance")
                put("surface_trust", SurfaceTrust.SOVEREIGN_LOCAL.name)
                put("scope", scopeWireId)
                put("preset", presetWireId)
                put("task_id", taskId)
                put("intent_digest_sha256", digest)
                put("command", cmd)
                put("text", text)
                put("preferred_model", "qwen2.5-coder:7b")
                put("ack_hmac_key_hex", hmacKey.joinToString("") { "%02x".format(it) })
            }.toString().toByteArray(StandardCharsets.UTF_8)
        } else {
            buildJsonObject {
                put("model", "gemma3:1b")
                put("prompt", "$directive. Return ONLY the revised text with no preamble:\n\n$text")
                put("stream", false)
            }.toString().toByteArray(StandardCharsets.UTF_8)
        }
    }

    private fun buildSubstrateAdvancePayload(
        substrate: ExecutionSubstrate,
        stepNum: Int,
        step: ProposedAdvanceStep,
        actionFp: String,
        previousContext: String
    ): ByteArray {
        return if (substrate == ExecutionSubstrate.NODE_BETA_5070TI) {
            val cmd = if (step.payload.trimStart().startsWith("/")) {
                step.payload.trim()
            } else {
                "/enhance [AutoAdvance $stepNum/$MAX_ADVANCE_STEPS ${step.operation}] ${step.payload}"
            }
            val taskId = "ime-adv-$stepNum-${monotonicClockMs()}"
            val digest = CapabilityCryptoSigner.sha256Hex(cmd.toByteArray(StandardCharsets.UTF_8))
            buildJsonObject {
                put("mode", "advance")
                put("step_index", stepNum)
                put("max_steps", MAX_ADVANCE_STEPS)
                put("operation", step.operation)
                put("action_fingerprint", actionFp)
                put("payload", step.payload)
                put("previous_context", previousContext)
                put("task_id", taskId)
                put("intent_digest_sha256", digest)
                put("command", cmd)
                put("preferred_model", "qwen2.5-coder:7b")
                put("ack_hmac_key_hex", hmacKey.joinToString("") { "%02x".format(it) })
            }.toString().toByteArray(StandardCharsets.UTF_8)
        } else {
            val ctxPrefix = if (previousContext.isNotBlank()) "Context:\n$previousContext\n\n" else ""
            buildJsonObject {
                put("model", "gemma3:1b")
                put("prompt", "${ctxPrefix}Step $stepNum (${step.operation}): ${step.payload}\nRespond concisely with actionable text only:")
                put("stream", false)
            }.toString().toByteArray(StandardCharsets.UTF_8)
        }
    }

    private fun extractResponseText(rawBody: String): String {
        if (rawBody.isBlank()) return ""
        return runCatching {
            val obj = json.parseToJsonElement(rawBody).jsonObject
            sequenceOf("enhanced_text", "result_text", "output_text", "response")
                .mapNotNull { key -> obj[key]?.jsonPrimitive?.content?.takeIf { it.isNotBlank() } }
                .firstOrNull()
                ?: obj["choices"]?.jsonArray?.firstOrNull()
                    ?.jsonObject?.get("message")?.jsonObject?.get("content")?.jsonPrimitive?.content
                ?: ""
        }.getOrDefault("")
    }

    @Synchronized
    private fun mintSignedReceipt(
        surfaceTrust: SurfaceTrust,
        targetPackage: String,
        cursorSelection: String,
        payloadUtf8: String,
        routedSubstrate: String,
        mode: String,
        actionFingerprint: String = ""
    ): Pair<String, String> {
        val prevHash = chainStore.loadTipHash()
        val nextNonce = nonceCounter.incrementAndGet()
        val nowNs = System.currentTimeMillis() * 1_000_000L
        val payloadSha = Rfc8785Jcs.sha256Hex(payloadUtf8.toByteArray(StandardCharsets.UTF_8))

        val coreEventMap = mapOf(
            "cursor_selection" to cursorSelection,
            "monotonic_nonce" to nextNonce.toString(),
            "payload_sha256" to payloadSha,
            "prev_hash" to prevHash,
            "surface_trust" to surfaceTrust.name,
            "target_package" to targetPackage,
            "timestamp_ns" to nowNs.toString()
        )
        val coreJcsBytes = Rfc8785Jcs.canonicalizeMap(coreEventMap).toByteArray(StandardCharsets.UTF_8)
        val eventHash = Rfc8785Jcs.sha256Hex(coreJcsBytes)

        val fullReceiptCore = mapOf(
            "action_fingerprint" to actionFingerprint.ifEmpty { payloadSha },
            "event_hash" to eventHash,
            "hardware_backed" to signer.hardwareBacked,
            "key_storage_tier" to signer.keyStorageTier,
            "mode" to mode,
            "monotonic_nonce" to nextNonce.toString(),
            "payload_sha256" to payloadSha,
            "prev_hash" to prevHash,
            "routed_substrate" to routedSubstrate,
            "schema" to "osiris.evidence-receipt.v2",
            "surface_trust" to surfaceTrust.name,
            "target_package" to targetPackage,
            "timestamp_ns" to nowNs.toString(),
            "wrapping_security_level" to signer.wrappingSecurityLevel
        )
        val signableBytes = Rfc8785Jcs.canonicalizeMap(fullReceiptCore).toByteArray(StandardCharsets.UTF_8)
        val signatureHex = signer.signUtf8(signableBytes)

        val signedEnvelopeJcs = Rfc8785Jcs.canonicalizeMap(
            fullReceiptCore + ("ed25519_signature" to signatureHex)
        )
        chainStore.persistTip(eventHash = eventHash, monotonicNonce = nextNonce, jsonlRecord = signedEnvelopeJcs)
        return eventHash to signedEnvelopeJcs
    }

    private fun remainingSeconds(startedMs: Long): Int {
        val elapsed = monotonicClockMs() - startedMs
        return ((MAX_ADVANCE_WALL_MS - elapsed).coerceAtLeast(0L) / 1000L).toInt()
    }
}
