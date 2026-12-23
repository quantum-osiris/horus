package org.osiris.android.execution

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put
import org.osiris.android.governance.ClaimsFirewallSys024
import org.osiris.android.governance.ProvenanceClass
import org.osiris.android.sdk.BrokerBellSelfTestResult
import org.osiris.android.sdk.CapabilityCryptoSigner
import org.osiris.android.sdk.ExecutionClassLabel
import java.io.BufferedReader
import java.io.File
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.URL
import java.nio.charset.StandardCharsets
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.MessageDigest
import java.security.PrivateKey
import java.security.SecureRandom
import java.security.Signature
import java.security.spec.PKCS8EncodedKeySpec
import java.security.spec.X509EncodedKeySpec
import java.util.Base64
import java.util.UUID

/**
 * Injectable HTTP transport for loopback (`127.0.0.1:8080`, `127.0.0.1:8790`) requests so unit
 * tests execute 100% offline with zero live sockets while production enforces `SameProfileLoopbackGuard`.
 */
data class BrokerHttpResponse(
    val statusCode: Int,
    val body: String,
    val errorDetail: String? = null
)

fun interface BrokerLoopbackHttpTransport {
    fun request(
        method: String,
        url: String,
        headers: Map<String, String>,
        bodyBytes: ByteArray?,
        connectTimeoutMs: Int,
        readTimeoutMs: Int
    ): BrokerHttpResponse
}

object DefaultBrokerLoopbackHttpTransport : BrokerLoopbackHttpTransport {
    override fun request(
        method: String,
        url: String,
        headers: Map<String, String>,
        bodyBytes: ByteArray?,
        connectTimeoutMs: Int,
        readTimeoutMs: Int
    ): BrokerHttpResponse {
        SameProfileLoopbackGuard.requireSameProfileLoopback(url)
        return try {
            val conn = (URL(url).openConnection() as HttpURLConnection).apply {
                requestMethod = method
                connectTimeout = connectTimeoutMs
                readTimeout = readTimeoutMs
                useCaches = false
                for ((k, v) in headers) setRequestProperty(k, v)
                if (bodyBytes != null) {
                    doOutput = true
                    setFixedLengthStreamingMode(bodyBytes.size)
                }
            }
            try {
                if (bodyBytes != null) {
                    conn.outputStream.use { it.write(bodyBytes) }
                }
                val code = conn.responseCode
                val stream = if (code in 200..299) conn.inputStream else (conn.errorStream ?: conn.inputStream)
                val text = stream?.let {
                    BufferedReader(InputStreamReader(it, StandardCharsets.UTF_8)).use { r -> r.readText() }
                }.orEmpty()
                BrokerHttpResponse(statusCode = code, body = text)
            } finally {
                conn.disconnect()
            }
        } catch (e: Throwable) {
            BrokerHttpResponse(
                statusCode = -1,
                body = "",
                errorDetail = "${e.javaClass.simpleName}: ${e.message ?: "connection failed"}"
            )
        }
    }
}

/**
 * RFC 8032 Ed25519 raw 32-byte keypair & signature helper (JDK 15+ / Android API 33+ JCA Ed25519).
 * Encodes/decodes raw 32-byte Ed25519 seeds and public keys via ASN.1 PKCS#8 and X.509 SPKI prefixes
 * so signatures interoperate byte-for-byte with `com.osiris.edge.bridge` and Python `cryptography`.
 */
object BrokerEd25519Crypto {
    // ASN.1 PKCS#8 prefix for a 32-byte raw Ed25519 private seed (OID 1.3.101.112)
    private val PKCS8_ED25519_PREFIX = byteArrayOf(
        0x30, 0x2e, 0x02, 0x01, 0x00, 0x30, 0x05, 0x06,
        0x03, 0x2b, 0x65, 0x70, 0x04, 0x22, 0x04, 0x20
    )

    // ASN.1 X.509 SPKI prefix for a 32-byte raw Ed25519 public key (OID 1.3.101.112)
    private val SPKI_ED25519_PREFIX = byteArrayOf(
        0x30, 0x2a, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65,
        0x70, 0x03, 0x21, 0x00
    )

    data class BrokerEd25519KeyPair(
        val privateKey: PrivateKey,
        val rawPublicKey32: ByteArray
    ) {
        val publicKeyB64: String = Base64.getEncoder().encodeToString(rawPublicKey32)
        val fingerprintSha256: String = Rfc8785Jcs.sha256Hex(rawPublicKey32)

        fun sign(message: ByteArray): ByteArray {
            val sig = Signature.getInstance("Ed25519")
            sig.initSign(privateKey)
            sig.update(message)
            return sig.sign()
        }

        fun signBase64(message: ByteArray): String =
            Base64.getEncoder().encodeToString(sign(message))
    }

    fun generateEphemeral(): BrokerEd25519KeyPair {
        val kp = KeyPairGenerator.getInstance("Ed25519").generateKeyPair()
        val spki = kp.public.encoded
        val rawPub = spki.copyOfRange(spki.size - 32, spki.size)
        return BrokerEd25519KeyPair(kp.private, rawPub)
    }

    fun loadOrCreate(seedAndPubFile: File): BrokerEd25519KeyPair {
        seedAndPubFile.parentFile?.mkdirs()
        if (seedAndPubFile.isFile) {
            val bytes = seedAndPubFile.readBytes()
            if (bytes.size == 64) {
                val seed32 = bytes.copyOfRange(0, 32)
                val pub32 = bytes.copyOfRange(32, 64)
                val priv = KeyFactory.getInstance("Ed25519")
                    .generatePrivate(PKCS8EncodedKeySpec(PKCS8_ED25519_PREFIX + seed32))
                return BrokerEd25519KeyPair(priv, pub32)
            }
        }
        val kp = KeyPairGenerator.getInstance("Ed25519").generateKeyPair()
        val pkcs8 = kp.private.encoded
        val seed32 = pkcs8.copyOfRange(pkcs8.size - 32, pkcs8.size)
        val spki = kp.public.encoded
        val pub32 = spki.copyOfRange(spki.size - 32, spki.size)
        seedAndPubFile.writeBytes(seed32 + pub32)
        seedAndPubFile.setReadable(false, false)
        seedAndPubFile.setReadable(true, true)
        seedAndPubFile.setWritable(false, false)
        seedAndPubFile.setWritable(true, true)
        return BrokerEd25519KeyPair(kp.private, pub32)
    }

    fun verifyBase64(publicKeyB64: String, message: ByteArray, signatureB64: String): Boolean {
        return try {
            val rawPub = Base64.getDecoder().decode(publicKeyB64.trim())
            val rawSig = Base64.getDecoder().decode(signatureB64.trim())
            if (rawPub.size != 32 || rawSig.size != 64) return false
            val pubKey = KeyFactory.getInstance("Ed25519")
                .generatePublic(X509EncodedKeySpec(SPKI_ED25519_PREFIX + rawPub))
            val verifier = Signature.getInstance("Ed25519")
            verifier.initVerify(pubKey)
            verifier.update(message)
            verifier.verify(rawSig)
        } catch (_: Throwable) {
            false
        }
    }

    fun jcsQuoteString(s: String): String = buildString(s.length + 2) {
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
                else -> if (ch.code < 0x20) {
                    append("\\u%04x".format(ch.code))
                } else {
                    append(ch)
                }
            }
        }
        append('"')
    }

    /** Canonicalizes any kotlinx.serialization JsonElement to RFC 8785 JCS UTF-8 string. */
    fun jcsCanonicalizeElement(element: JsonElement): String = when (element) {
        is JsonNull -> "null"
        is JsonPrimitive -> {
            if (element.isString) {
                jcsQuoteString(element.content)
            } else {
                element.booleanOrNull?.toString()
                    ?: element.longOrNull?.toString()
                    ?: element.content
            }
        }
        is JsonArray -> element.joinToString(",", "[", "]") { jcsCanonicalizeElement(it) }
        is JsonObject -> {
            val sortedKeys = element.keys.sortedWith { a, b ->
                val minL = minOf(a.length, b.length)
                var cmp = 0
                for (i in 0 until minL) {
                    val d = a[i].code - b[i].code
                    if (d != 0) {
                        cmp = d
                        break
                    }
                }
                if (cmp != 0) cmp else a.length - b.length
            }
            sortedKeys.joinToString(",", "{", "}") { k ->
                "${jcsQuoteString(k)}:${jcsCanonicalizeElement(element.getValue(k))}"
            }
        }
    }
}

/**
 * Deterministic Grounding Corpus & SYS-024 filter shared across all 4 broker tiers.
 * Mirrors `quantum-ide/lib/osiris/grounding-corpus.ts` (`corpus_sha256 = 9b51d9011ae4e0ae...`).
 */
object GroundingCorpusGate {
    const val BASELINE_CORPUS_SHA256 = "9b51d9011ae4e0ae62a617ff27cad02089d163a6572d9f9ac3aed277d89e7fee"

    private val UNGROUNDED_ADVANTAGE_PATTERNS: List<Pair<Regex, String>> = listOf(
        Regex("""(?i)\bquantum\s+(?:advantage|supremacy)\b""") to
            "Unsupported quantum advantage/supremacy claim outside grounding corpus",
        Regex("""(?i)\bexponential\s+quantum\s+speedup\b""") to
            "Unverified exponential speedup claim",
        Regex("""(?i)\bhardware[_\s-]*attested\b.*\b(?:simulator|statevector|offline)\b""") to
            "Simulator output cannot claim HARDWARE_ATTESTED (SYS-024)"
    )

    fun filterGroundedText(text: String): Pair<String, List<String>> {
        val trimmed = text.trim()
        if (trimmed.isEmpty()) return "" to emptyList()
        val segments = trimmed
            .split(Regex("""(?<=[.!?])\s+|\n+"""))
            .map { it.trim() }
            .filter { it.isNotEmpty() }

        val kept = mutableListOf<String>()
        val dropped = mutableListOf<String>()

        for (seg in segments) {
            val reasons = mutableListOf<String>()
            val sys024 = ClaimsFirewallSys024.evaluate(seg, ProvenanceClass.SIMULATED)
            reasons.addAll(sys024.violations)
            for ((rx, msg) in UNGROUNDED_ADVANTAGE_PATTERNS) {
                if (rx.containsMatchIn(seg)) reasons += msg
            }
            if (reasons.isEmpty()) {
                kept += seg
            } else {
                dropped += "$seg [${reasons.distinct().joinToString("; ")}]"
            }
        }
        return kept.joinToString(" ").trimEnd('\r', '\n') to dropped
    }

    fun buildEnhanceDirective(presetWireId: String, instruction: String): String {
        val base = when (presetWireId.lowercase()) {
            "outreach_exec" ->
                "Rewrite as clear, natural, credible executive outreach or status prose. Keep a human professional voice (never turn prose into a code snippet). Preserve verified hashes/run IDs and make zero quantum-advantage or refuted-constant claims."
            "concise" ->
                "Tighten and shorten while preserving exact factual meaning, caveats, run IDs, and literal identifiers. Keep prose as natural prose."
            "code_qasm_dna" ->
                "Refine into clean, valid code, OpenQASM 3, or dna::}{::lang preserving literal identifiers with no stubs and no markdown fences unless already present."
            else ->
                "Polish for clarity while preserving the author's prose or technical register, literal identifiers (dna::}{::lang), and strict SYS-024 claims grounding."
        }
        return if (instruction.isNotBlank()) "$base Direction: ${instruction.trim()}" else base
    }
}

/**
 * Signed Ed25519 client for `com.osiris.edge.bridge` (`http://127.0.0.1:8080`).
 * Never calls raw unauthenticated `:11434` (NEXUS Invariant 4).
 */
class EdgeBridgeSignedClient(
    private val clientKeyPair: BrokerEd25519Crypto.BrokerEd25519KeyPair = BrokerEd25519Crypto.generateEphemeral(),
    private val transport: BrokerLoopbackHttpTransport = DefaultBrokerLoopbackHttpTransport,
    private val baseUrl: String = "http://127.0.0.1:8080",
    private val epochSecondsProvider: () -> Long = { System.currentTimeMillis() / 1000L }
) {
    private val json = Json { ignoreUnknownKeys = true }

    @Volatile
    private var cachedBridgePubkeyB64: String? = null

    data class BridgeHealthStatus(
        val online: Boolean,
        val modelLoaded: Boolean,
        val activeModel: String,
        val activeBackend: String,
        val ledgerRows: Int,
        val headHash: String,
        val enrolledKeys: Int,
        val bridgePubkeyB64: String?
    )

    data class BridgeCompletionOutcome(
        val ok: Boolean,
        val content: String,
        val modelUsed: String,
        val backendUsed: String,
        val ledgerRowHash: String,
        val attestationVerified: Boolean,
        val failureCode: String? = null,
        val failureDetail: String? = null
    )

    fun probeStatus(): BridgeHealthStatus {
        val readyResp = transport.request("GET", "$baseUrl/readyz", emptyMap(), null, 500, 900)
        if (readyResp.statusCode != 200) {
            return BridgeHealthStatus(
                online = false,
                modelLoaded = false,
                activeModel = "offline",
                activeBackend = "offline",
                ledgerRows = 0,
                headHash = "",
                enrolledKeys = 0,
                bridgePubkeyB64 = null
            )
        }
        val readyObj = runCatching { json.parseToJsonElement(readyResp.body).jsonObject }.getOrNull()
        val rows = readyObj?.get("rows")?.jsonPrimitive?.intOrNull ?: 0
        val headHash = readyObj?.get("head_hash")?.jsonPrimitive?.content.orEmpty()
        val enrolled = readyObj?.get("enrolled_keys")?.jsonPrimitive?.intOrNull ?: 0
        val backend = readyObj?.get("backend")?.jsonPrimitive?.content ?: "no model"
        val explicitLoaded = readyObj?.get("model_loaded")?.jsonPrimitive?.booleanOrNull
        val activeModel = readyObj?.get("active_model")?.jsonPrimitive?.content
            ?: if (backend.contains("->")) backend.substringAfter("->").trim().trimEnd(')') else "no model"
        val modelLoaded = explicitLoaded ?: (
            backend != "no model" &&
                !backend.contains("Deterministic Edge Kernel", ignoreCase = true) &&
                activeModel != "none" &&
                activeModel != "osiris-sovereign-edge-v1"
            )

        val pubB64 = fetchOrCacheBridgePubkey()
        return BridgeHealthStatus(
            online = true,
            modelLoaded = modelLoaded,
            activeModel = if (modelLoaded) activeModel else "no model",
            activeBackend = if (modelLoaded) backend else "no model",
            ledgerRows = rows,
            headHash = headHash,
            enrolledKeys = enrolled,
            bridgePubkeyB64 = pubB64
        )
    }

    private fun fetchOrCacheBridgePubkey(): String? {
        cachedBridgePubkeyB64?.let { return it }
        val idResp = transport.request("GET", "$baseUrl/v1/node/identity", emptyMap(), null, 500, 900)
        if (idResp.statusCode != 200) return null
        val pub = runCatching {
            json.parseToJsonElement(idResp.body).jsonObject["public_key_b64"]?.jsonPrimitive?.content
        }.getOrNull()?.takeIf { it.isNotBlank() }
        if (pub != null) cachedBridgePubkeyB64 = pub
        return pub
    }

    private fun ensureClientKeyEnrolledIfBootstrap(enrolledKeys: Int) {
        if (enrolledKeys > 0) return
        val enrollBody = buildJsonObject {
            put("node_id", "osiris_android_broker")
            put("public_key_b64", clientKeyPair.publicKeyB64)
        }.toString().toByteArray(StandardCharsets.UTF_8)
        transport.request(
            method = "POST",
            url = "$baseUrl/v1/keys/enroll",
            headers = mapOf("Content-Type" to "application/json"),
            bodyBytes = enrollBody,
            connectTimeoutMs = 600,
            readTimeoutMs = 1200
        )
    }

    fun sendSignedChatCompletion(
        prompt: String,
        requestedModel: String = "gemma3:1b"
    ): BridgeCompletionOutcome {
        val status = probeStatus()
        if (!status.online) {
            return BridgeCompletionOutcome(
                ok = false,
                content = "",
                modelUsed = "none",
                backendUsed = "offline",
                ledgerRowHash = "",
                attestationVerified = false,
                failureCode = "EDGE_BRIDGE_OFFLINE",
                failureDetail = "Edge Bridge (:8080) is not listening — open OSIRIS Edge Bridge service"
            )
        }
        ensureClientKeyEnrolledIfBootstrap(status.enrolledKeys)

        val tsStr = epochSecondsProvider().toString()
        val payloadBytes = buildJsonObject {
            put("model", requestedModel)
            put("client_request_id", UUID.randomUUID().toString())
            put(
                "messages",
                buildJsonArray {
                    add(
                        buildJsonObject {
                            put("role", "user")
                            put("content", prompt)
                        }
                    )
                }
            )
        }.toString().toByteArray(StandardCharsets.UTF_8)

        val signedMessage = tsStr.toByteArray(StandardCharsets.UTF_8) +
            ".".toByteArray(StandardCharsets.UTF_8) +
            payloadBytes
        val sigB64 = clientKeyPair.signBase64(signedMessage)

        val resp = transport.request(
            method = "POST",
            url = "$baseUrl/v1/chat/completions",
            headers = mapOf(
                "Content-Type" to "application/json; charset=utf-8",
                "X-Timestamp" to tsStr,
                "X-Signature-Ed25519" to sigB64
            ),
            bodyBytes = payloadBytes,
            connectTimeoutMs = 1_000,
            readTimeoutMs = 30_000
        )

        if (resp.statusCode == 503) {
            val errObj = runCatching { json.parseToJsonElement(resp.body).jsonObject }.getOrNull()
            val code = errObj?.get("error_code")?.jsonPrimitive?.content ?: "NO_LOCAL_MODEL_LOADED"
            val msg = errObj?.get("error")?.jsonPrimitive?.content
                ?: "No local model loaded on Edge Bridge (:8080)"
            return BridgeCompletionOutcome(
                ok = false,
                content = "",
                modelUsed = "no model",
                backendUsed = "no model",
                ledgerRowHash = errObj?.get("ledger_row_hash")?.jsonPrimitive?.content.orEmpty(),
                attestationVerified = false,
                failureCode = code,
                failureDetail = msg
            )
        }

        if (resp.statusCode != 200) {
            return BridgeCompletionOutcome(
                ok = false,
                content = "",
                modelUsed = "none",
                backendUsed = status.activeBackend,
                ledgerRowHash = "",
                attestationVerified = false,
                failureCode = "EDGE_BRIDGE_HTTP_${resp.statusCode}",
                failureDetail = resp.errorDetail ?: resp.body.take(140).ifBlank { "HTTP ${resp.statusCode}" }
            )
        }

        val sb = StringBuilder()
        val chunkDigest = MessageDigest.getInstance("SHA-256")
        var attestationObj: JsonObject? = null
        var echoDetected = false

        for (rawLine in resp.body.lines()) {
            val trimmed = rawLine.trim()
            if (!trimmed.startsWith("data:")) continue
            val dataPayload = trimmed.removePrefix("data:").trim()
            if (dataPayload == "[DONE]" || dataPayload.isEmpty()) continue
            val frame = runCatching { json.parseToJsonElement(dataPayload).jsonObject }.getOrNull() ?: continue
            if (frame.containsKey("osiris_attestation")) {
                attestationObj = frame["osiris_attestation"]?.jsonObject
                continue
            }
            if (frame.containsKey("echo_intent") || frame["status"]?.jsonPrimitive?.content == "ACKNOWLEDGED") {
                echoDetected = true
            }
            chunkDigest.update((dataPayload + "\n").toByteArray(StandardCharsets.UTF_8))
            val delta = frame["choices"]?.jsonArray?.firstOrNull()
                ?.jsonObject?.get("delta")?.jsonObject?.get("content")?.jsonPrimitive?.content
            if (!delta.isNullOrEmpty()) {
                sb.append(delta)
            }
        }

        if (echoDetected || sb.isEmpty()) {
            return BridgeCompletionOutcome(
                ok = false,
                content = "",
                modelUsed = "no model",
                backendUsed = "no model",
                ledgerRowHash = "",
                attestationVerified = false,
                failureCode = "NO_LOCAL_MODEL_LOADED",
                failureDetail = "Edge Bridge (:8080) returned diagnostic echo (no .litertlm bundle or Ollama gemma3:1b active)"
            )
        }

        val bridgePub = status.bridgePubkeyB64 ?: fetchOrCacheBridgePubkey()
        val att = attestationObj
        val expectedRespSha = chunkDigest.digest().joinToString("") { "%02x".format(it) }
        val expectedReqSha = Rfc8785Jcs.sha256Hex(payloadBytes)
        val attVerified = if (bridgePub != null && att != null) {
            verifyEdgeAttestation(bridgePub, att, expectedReqSha = expectedReqSha, expectedRespSha = expectedRespSha)
        } else {
            false
        }

        if (!attVerified) {
            return BridgeCompletionOutcome(
                ok = false,
                content = "",
                modelUsed = status.activeModel,
                backendUsed = status.activeBackend,
                ledgerRowHash = "",
                attestationVerified = false,
                failureCode = "EDGE_ATTESTATION_UNVERIFIED",
                failureDetail = "Edge Bridge response failed Ed25519 osiris_attestation verification"
            )
        }

        val ledgerHash = att?.get("ledger_row_hash")?.jsonPrimitive?.content.orEmpty()
        return BridgeCompletionOutcome(
            ok = true,
            content = sb.toString().trimEnd('\r', '\n'),
            modelUsed = status.activeModel,
            backendUsed = status.activeBackend,
            ledgerRowHash = ledgerHash,
            attestationVerified = true
        )
    }

    fun runBellParitySelfTest(): BrokerBellSelfTestResult {
        val resp = transport.request("GET", "$baseUrl/v1/selftest/bell", emptyMap(), null, 600, 2_000)
        if (resp.statusCode != 200) {
            return BrokerBellSelfTestResult(
                ok = false,
                errorSummary = resp.errorDetail ?: "Edge Bridge /v1/selftest/bell returned HTTP ${resp.statusCode}"
            )
        }
        val obj = runCatching { json.parseToJsonElement(resp.body).jsonObject }.getOrNull()
            ?: return BrokerBellSelfTestResult(ok = false, errorSummary = "Invalid JSON from /v1/selftest/bell")
        val counts = obj["counts"]?.jsonObject
        val c00 = counts?.get("00")?.jsonPrimitive?.intOrNull ?: 0
        val c11 = counts?.get("11")?.jsonPrimitive?.intOrNull ?: 0
        val outSha = obj["output_sha256"]?.jsonPrimitive?.content.orEmpty()
        val rcptSha = obj["receipt_sha256"]?.jsonPrimitive?.content.orEmpty()
        val bridgePub = fetchOrCacheBridgePubkey()
        val att = obj["osiris_attestation"]?.jsonObject
        val reqSha = Rfc8785Jcs.sha256Hex("GET /v1/selftest/bell".toByteArray(StandardCharsets.UTF_8))
        val attOk = bridgePub != null && att != null &&
            verifyEdgeAttestation(bridgePub, att, expectedReqSha = reqSha, expectedRespSha = rcptSha)
        val goldenOk = c00 == 494 && c11 == 530 &&
            outSha == "75aaceb741ced419dcf46139e6147fac764a2967c36a8b8e31a6b19562af4293" &&
            rcptSha == "6b51f3e2762fab660f9ffa34af7b8d1117445ef216552dde595ca594e09628b9"
        return BrokerBellSelfTestResult(
            ok = goldenOk && attOk,
            seed = 42,
            shots = 1024,
            count00 = c00,
            count11 = c11,
            outputSha256 = outSha,
            receiptSha256 = rcptSha,
            attestationVerified = attOk,
            executionClass = ExecutionClassLabel.EDGE_MOBILE,
            hardware = false,
            errorSummary = if (!goldenOk) "Golden Bell vector mismatch" else if (!attOk) "Ed25519 attestation failed" else null
        )
    }

    private fun verifyEdgeAttestation(
        bridgePubkeyB64: String,
        att: JsonObject,
        expectedReqSha: String,
        expectedRespSha: String
    ): Boolean {
        val reqSha = att["request_sha256"]?.jsonPrimitive?.content ?: return false
        val respSha = att["response_sha256"]?.jsonPrimitive?.content ?: return false
        if (!CapabilityCryptoSigner.constantTimeEquals(reqSha, expectedReqSha)) return false
        if (!CapabilityCryptoSigner.constantTimeEquals(respSha, expectedRespSha)) return false
        val sigB64 = att["signature_b64"]?.jsonPrimitive?.content ?: return false
        val withoutSig = JsonObject(att.filterKeys { it != "signature_b64" })
        val canonical = BrokerEd25519Crypto.jcsCanonicalizeElement(withoutSig)
        val preimage = ("OSIRIS-EDGE-ATTESTATION-V1.$canonical").toByteArray(StandardCharsets.UTF_8)
        return BrokerEd25519Crypto.verifyBase64(bridgePubkeyB64, preimage, sigB64)
    }
}

/**
 * B10 Ed25519 Challenge-Response Verifier & Grounded Enhance Client for Node Beta (`127.0.0.1:8790`).
 *
 * Replaces the raw 80 ms TCP socket connect probe (which false-positived whenever `adb reverse`
 * listened on the phone even while the Beta worker was stopped!) with a real HTTP `/healthz?challenge=<hex>`
 * Ed25519 signature verification against an operator-pinned Beta public key.
 */
class BetaB10ChallengeClient(
    private val transport: BrokerLoopbackHttpTransport = DefaultBrokerLoopbackHttpTransport,
    private val baseUrl: String = "http://127.0.0.1:8790",
    private val random: SecureRandom = SecureRandom(),
    private val requestSigner: BetaClientRequestSigner? = null
) {
    companion object {
        const val HEALTH_DOMAIN = "OSIRIS-BETA-HEALTH-V1"
        const val RECEIPT_DOMAIN = "OSIRIS-BETA-RECEIPT-V1"
    }

    private val json = Json { ignoreUnknownKeys = true }

    data class BetaVerificationStatus(
        val httpReachable: Boolean,
        val signatureVerified: Boolean,
        val models: List<String>,
        val observedPubkeyB64: String,
        val statusReason: String
    )

    data class BetaEnhanceOutcome(
        val ok: Boolean,
        val outputText: String,
        val droppedClaims: List<String>,
        val modelUsed: String,
        val receiptSha256: String,
        val signatureVerified: Boolean,
        val warningBanner: String? = null,
        val failureCode: String? = null,
        val failureDetail: String? = null
    )

    fun probeAndVerify(pinnedPubkeyB64: String): BetaVerificationStatus {
        val challengeBytes = ByteArray(16).also { random.nextBytes(it) }
        val challengeHex = challengeBytes.joinToString("") { "%02x".format(it) }

        val resp = transport.request(
            method = "GET",
            url = "$baseUrl/healthz?challenge=$challengeHex",
            headers = mapOf("Accept" to "application/json"),
            bodyBytes = null,
            connectTimeoutMs = 450,
            readTimeoutMs = 1_100
        )

        if (resp.statusCode != 200 || resp.body.isBlank()) {
            return BetaVerificationStatus(
                httpReachable = false,
                signatureVerified = false,
                models = emptyList(),
                observedPubkeyB64 = "",
                statusReason = "BETA_STOPPED_OR_TUNNEL_DEAD"
            )
        }

        val obj = runCatching { json.parseToJsonElement(resp.body).jsonObject }.getOrNull()
            ?: return BetaVerificationStatus(
                httpReachable = false,
                signatureVerified = false,
                models = emptyList(),
                observedPubkeyB64 = "",
                statusReason = "INVALID_HEALTHZ_JSON"
            )

        val echoedChallenge = obj["challenge"]?.jsonPrimitive?.content.orEmpty()
        val sigB64 = obj["worker_signature_ed25519_b64"]?.jsonPrimitive?.content.orEmpty()
        val workerPub = obj["worker_pubkey_ed25519_b64"]?.jsonPrimitive?.content.orEmpty()
        val models = obj["models"]?.jsonArray?.mapNotNull { it.jsonPrimitive.content } ?: emptyList()

        if (!CapabilityCryptoSigner.constantTimeEquals(echoedChallenge, challengeHex)) {
            return BetaVerificationStatus(
                httpReachable = true,
                signatureVerified = false,
                models = models,
                observedPubkeyB64 = workerPub,
                statusReason = "CHALLENGE_MISMATCH_OR_OLD_WORKER"
            )
        }

        val cleanPinned = pinnedPubkeyB64.trim()
        if (cleanPinned.isEmpty()) {
            return BetaVerificationStatus(
                httpReachable = true,
                signatureVerified = false,
                models = models,
                observedPubkeyB64 = workerPub,
                statusReason = "UNPINNED_BETA_KEY"
            )
        }

        if (workerPub != cleanPinned) {
            return BetaVerificationStatus(
                httpReachable = true,
                signatureVerified = false,
                models = models,
                observedPubkeyB64 = workerPub,
                statusReason = "PINNED_PUBKEY_MISMATCH"
            )
        }

        val signedBody = JsonObject(obj.filterKeys { it != "signing_domain" && it != "worker_signature_ed25519_b64" })
        val canonical = BrokerEd25519Crypto.jcsCanonicalizeElement(signedBody)
        val preimage = ("$HEALTH_DOMAIN.$canonical").toByteArray(StandardCharsets.UTF_8)
        val verified = BrokerEd25519Crypto.verifyBase64(cleanPinned, preimage, sigB64)

        return BetaVerificationStatus(
            httpReachable = true,
            signatureVerified = verified,
            models = models,
            observedPubkeyB64 = workerPub,
            statusReason = if (verified) "VERIFIED_B10_ED25519" else "INVALID_ED25519_SIGNATURE"
        )
    }

    fun sendGroundedEnhance(
        draft: String,
        presetWireId: String,
        instruction: String,
        pinnedPubkeyB64: String,
        allowUnpinnedPerRequest: Boolean
    ): BetaEnhanceOutcome {
        val check = probeAndVerify(pinnedPubkeyB64)
        if (!check.httpReachable) {
            return BetaEnhanceOutcome(
                ok = false,
                outputText = "",
                droppedClaims = emptyList(),
                modelUsed = "none",
                receiptSha256 = "",
                signatureVerified = false,
                failureCode = check.statusReason,
                failureDetail = "Beta worker (:8790) did not answer HTTP /healthz (${check.statusReason})"
            )
        }

        if (!check.signatureVerified && !allowUnpinnedPerRequest) {
            return BetaEnhanceOutcome(
                ok = false,
                outputText = "",
                droppedClaims = emptyList(),
                modelUsed = "none",
                receiptSha256 = "",
                signatureVerified = false,
                failureCode = check.statusReason,
                failureDetail = "Beta (:8790) refused: ${check.statusReason} (pin Beta Ed25519 key or enable single-request override)"
            )
        }

        val reqBytes = buildJsonObject {
            put("task_id", "broker-enh-${UUID.randomUUID().toString().take(12)}")
            put("preset", presetWireId)
            put("instruction", instruction)
            put("draft", draft)
            put("preferred_model", "qwen2.5-coder:7b")
        }.toString().toByteArray(StandardCharsets.UTF_8)

        val enhanceUrl = "$baseUrl/v1/enhance"
        val resp = transport.request(
            method = "POST",
            url = enhanceUrl,
            headers = mapOf("Content-Type" to "application/json; charset=utf-8") +
                requestSigner?.headersFor("POST", enhanceUrl, reqBytes).orEmpty(),
            bodyBytes = reqBytes,
            connectTimeoutMs = 1_000,
            readTimeoutMs = 30_000
        )

        if (resp.statusCode != 200) {
            return BetaEnhanceOutcome(
                ok = false,
                outputText = "",
                droppedClaims = emptyList(),
                modelUsed = "none",
                receiptSha256 = "",
                signatureVerified = check.signatureVerified,
                failureCode = "BETA_HTTP_${resp.statusCode}",
                failureDetail = resp.errorDetail ?: resp.body.take(140)
            )
        }

        val obj = runCatching { json.parseToJsonElement(resp.body).jsonObject }.getOrNull()
            ?: return BetaEnhanceOutcome(
                ok = false,
                outputText = "",
                droppedClaims = emptyList(),
                modelUsed = "none",
                receiptSha256 = "",
                signatureVerified = false,
                failureCode = "BETA_INVALID_JSON",
                failureDetail = "Malformed JSON from Beta /v1/enhance"
            )

        val receiptBody = obj["receipt_body"]?.jsonObject
        val sigB64 = obj["worker_signature_ed25519_b64"]?.jsonPrimitive?.content.orEmpty()
        val cleanPinned = pinnedPubkeyB64.trim()
        var receiptVerified = false
        if (cleanPinned.isNotEmpty() && receiptBody != null && sigB64.isNotEmpty()) {
            val canonical = BrokerEd25519Crypto.jcsCanonicalizeElement(receiptBody)
            val preimage = ("$RECEIPT_DOMAIN.$canonical").toByteArray(StandardCharsets.UTF_8)
            receiptVerified = BrokerEd25519Crypto.verifyBase64(cleanPinned, preimage, sigB64)
            if (!receiptVerified) {
                return BetaEnhanceOutcome(
                    ok = false,
                    outputText = "",
                    droppedClaims = emptyList(),
                    modelUsed = "none",
                    receiptSha256 = "",
                    signatureVerified = false,
                    failureCode = "BETA_RECEIPT_SIG_INVALID",
                    failureDetail = "Beta response failed Ed25519 receipt signature verification"
                )
            }
        }

        val outText = obj["output_text"]?.jsonPrimitive?.content.orEmpty().trimEnd('\r', '\n')
        val dropped = obj["dropped_claims"]?.jsonArray?.mapNotNull { it.jsonPrimitive.content }.orEmpty()
        val modelUsed = obj["model_used"]?.jsonPrimitive?.content ?: "qwen2.5-coder:7b"
        val rcptSha = obj["receipt_jcs_sha256"]?.jsonPrimitive?.content.orEmpty()

        return BetaEnhanceOutcome(
            ok = outText.isNotBlank(),
            outputText = outText,
            droppedClaims = dropped,
            modelUsed = modelUsed,
            receiptSha256 = rcptSha,
            signatureVerified = receiptVerified,
            warningBanner = if (!receiptVerified) "⚠ UNPINNED BETA LOOPBACK (per-request override)" else null,
            failureCode = if (outText.isBlank()) "EMPTY_BETA_OUTPUT" else null,
            failureDetail = if (outText.isBlank()) "Beta worker returned empty output after grounding" else null
        )
    }
}
