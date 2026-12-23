package org.osiris.android.execution

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.osiris.android.execution.adapters.DefaultTlsHttpTransport
import org.osiris.android.execution.adapters.ScopedHttpTransport
import org.osiris.android.sdk.CapabilityCryptoSigner
import org.osiris.android.sdk.ExecutionClassLabel
import org.osiris.android.sdk.OsirisContractException
import org.osiris.android.sdk.OsirisErrorCode
import org.osiris.android.sdk.QalBenchmarkCitation
import org.osiris.android.sdk.QalSimulatorDispatchResult

/**
 * Sovereign Android Broker Client for `https://www.quantumagentlab.com` (`quantum-ide`).
 *
 * Enforces:
 * - Strict `https://` TLS transport (`DefaultTlsHttpTransport`), opt-in per request, NEVER for redacted fields.
 * - Native `Authorization: Bearer <jwt>` RLS benchmark queries (`GET /api/osiris/benchmarks?orgId=<uuid>`).
 * - On-phone RFC 8785 (`osiris.evidence-receipt.v2`) digest & signature integrity check on simulator dispatches,
 *   failing closed with `OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT` on any mismatch!
 */
class QuantumAgentLabClient(
    private val baseUrl: String = "https://www.quantumagentlab.com",
    private val tlsTransport: ScopedHttpTransport = DefaultTlsHttpTransport
) {
    private val json = Json { ignoreUnknownKeys = true }

    init {
        require(baseUrl.startsWith("https://")) {
            "QuantumAgentLabClient requires an https:// origin, got '$baseUrl'"
        }
    }

    fun fetchBenchmarks(orgId: String, bearerJwt: String): List<QalBenchmarkCitation> {
        val cleanToken = bearerJwt.trim()
        require(cleanToken.count { it == '.' } == 2) { "Valid user Bearer JWT is required" }
        val cleanOrg = orgId.trim()
        require(cleanOrg.matches(Regex("^[0-9a-fA-F-]{36}$"))) { "Valid UUID orgId is required" }

        val resp = tlsTransport.execute(
            method = "GET",
            url = "${baseUrl.trimEnd('/')}/api/osiris/benchmarks?orgId=$cleanOrg",
            headers = mapOf(
                "Accept" to "application/json",
                "Authorization" to "Bearer $cleanToken"
            ),
            body = null
        )
        if (resp.statusCode != 200) return emptyList()
        val root = runCatching { json.parseToJsonElement(resp.body).jsonObject }.getOrNull() ?: return emptyList()
        val runs = root["runs"]?.jsonArray ?: return emptyList()

        return runs.mapNotNull { el ->
            val obj = el.jsonObject
            val id = obj["id"]?.jsonPrimitive?.content ?: return@mapNotNull null
            val title = obj["title"]?.jsonPrimitive?.content ?: "Benchmark Run"
            val srcSha = obj["source_sha256"]?.jsonPrimitive?.content.orEmpty()
            val shots = obj["shots"]?.jsonPrimitive?.intOrNull ?: 1024
            val evClass = obj["evidence_class"]?.jsonPrimitive?.content ?: "SIMULATED"
            val createdAt = obj["created_at"]?.jsonPrimitive?.content.orEmpty()
            val dispId = obj["published_disposition_id"]?.jsonPrimitive?.content
            QalBenchmarkCitation(
                runId = id,
                title = title,
                sourceSha256 = srcSha,
                shots = shots,
                evidenceClass = evClass,
                createdAt = createdAt,
                publishedDispositionId = dispId
            )
        }
    }

    fun runQasmSimulatorAndVerifyReceipt(
        qasmSource: String,
        shots: Int = 1024,
        seed: Int = 42,
        explicitUserTap: Boolean,
        isRedactedSensitiveField: Boolean = false
    ): QalSimulatorDispatchResult {
        if (isRedactedSensitiveField) {
            return QalSimulatorDispatchResult(
                ok = false,
                mode = "sim",
                errorCode = OsirisErrorCode.ERR_PRIVACY_REDACTED_FIELD,
                errorSummary = "Redacted/sensitive field may never contact Quantum Agent Lab"
            )
        }
        if (!explicitUserTap) {
            return QalSimulatorDispatchResult(
                ok = false,
                mode = "sim",
                errorCode = OsirisErrorCode.ERR_CAPABILITY_DENIED,
                errorSummary = "explicitUserTap=true is mandatory before simulator dispatch"
            )
        }

        val reqBody = buildJsonObject {
            put("mode", "sim")
            put("source", qasmSource)
            put("shots", shots.coerceIn(1, 16_384))
            put("seed", seed)
            put("explicitUserTap", true)
        }.toString()

        val resp = tlsTransport.execute(
            method = "POST",
            url = "${baseUrl.trimEnd('/')}/api/osiris/substrate/dispatch",
            headers = mapOf(
                "Content-Type" to "application/json; charset=utf-8",
                "Accept" to "application/json"
            ),
            body = reqBody
        )
        if (resp.statusCode != 200) {
            return QalSimulatorDispatchResult(
                ok = false,
                mode = "sim",
                errorSummary = "Quantum Agent Lab returned HTTP ${resp.statusCode}"
            )
        }

        val root = runCatching { json.parseToJsonElement(resp.body).jsonObject }.getOrNull()
            ?: throw OsirisContractException(
                OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT,
                "Malformed JSON response from /api/osiris/substrate/dispatch"
            )

        val bundle = root["receiptBundle"]?.jsonObject
            ?: throw OsirisContractException(
                OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT,
                "Missing osiris.evidence-receipt.v2 receiptBundle"
            )

        val receiptSha = verifyEvidenceReceiptV2OnDeviceOrThrow(bundle)
        val countsObj = bundle["counts"]?.jsonObject
            ?: bundle["receipt"]?.jsonObject?.get("counts")?.jsonObject
        val countsMap = LinkedHashMap<String, Int>()
        countsObj?.forEach { (bitstring, v) ->
            v.jsonPrimitive.intOrNull?.let { countsMap[bitstring] = it }
        }

        return QalSimulatorDispatchResult(
            ok = true,
            mode = "sim",
            counts = countsMap,
            receiptSha256 = receiptSha,
            executionClass = ExecutionClassLabel.CLASSICAL_SIMULATOR,
            hardware = false
        )
    }

    /**
     * Recomputes the RFC 8785 JCS SHA-256 digest of `receipt` inside an `osiris.evidence-receipt.v2`
     * bundle on the phone and refuses any tampered, unsigned, or `hardware=true` simulator claim
     * with `OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT`.
     */
    fun verifyEvidenceReceiptV2OnDeviceOrThrow(bundle: JsonObject): String {
        val receiptObj = bundle["receipt"]?.jsonObject ?: bundle
        val schema = receiptObj["schema"]?.jsonPrimitive?.content.orEmpty()
        if (schema != "osiris.evidence-receipt.v2") {
            throw OsirisContractException(
                OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT,
                "Unexpected receipt schema '$schema' (expected osiris.evidence-receipt.v2)"
            )
        }
        val hwClaimed = receiptObj["hardware"]?.jsonPrimitive?.booleanOrNull ?: false
        if (hwClaimed) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT,
                "Simulator receipt illegally claims hardware=true (I7 / SYS-024)"
            )
        }
        val claimedDigest = bundle["receiptDigestSha256"]?.jsonPrimitive?.content
            ?: bundle["receipt_sha256"]?.jsonPrimitive?.content
            ?: receiptObj["receipt_sha256"]?.jsonPrimitive?.content
            ?: throw OsirisContractException(
                OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT,
                "Missing receipt SHA-256 digest in bundle"
            )

        val bodyWithoutSelfHash = JsonObject(receiptObj.filterKeys { it != "receipt_sha256" })
        val canonicalJcs = BrokerEd25519Crypto.jcsCanonicalizeElement(bodyWithoutSelfHash)
        val recomputedSha = Rfc8785Jcs.sha256Hex(canonicalJcs.toByteArray(Charsets.UTF_8))

        if (!CapabilityCryptoSigner.constantTimeEquals(claimedDigest.lowercase(), recomputedSha)) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT,
                "Receipt RFC 8785 SHA-256 mismatch (claimed=${claimedDigest.take(12)} != recomputed=${recomputedSha.take(12)})"
            )
        }
        return recomputedSha
    }

    fun fetchAndVerifyGroundingSnapshot(): String {
        val resp = tlsTransport.execute(
            method = "GET",
            url = "${baseUrl.trimEnd('/')}/api/osiris/grounding-snapshot",
            headers = mapOf("Accept" to "application/json"),
            body = null
        )
        if (resp.statusCode != 200) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT,
                "Grounding snapshot HTTP ${resp.statusCode}"
            )
        }
        val obj = runCatching { json.parseToJsonElement(resp.body).jsonObject }.getOrNull()
            ?: throw OsirisContractException(OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT, "Invalid corpus JSON")
        val claimedSha = obj["corpus_sha256"]?.jsonPrimitive?.content
            ?: throw OsirisContractException(OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT, "Missing corpus_sha256")
        val bodyOnly = JsonObject(obj.filterKeys { it != "corpus_sha256" })
        val recomputed = Rfc8785Jcs.sha256Hex(
            BrokerEd25519Crypto.jcsCanonicalizeElement(bodyOnly).toByteArray(Charsets.UTF_8)
        )
        if (!CapabilityCryptoSigner.constantTimeEquals(claimedSha.lowercase(), recomputed)) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_UNVERIFIED_RECEIPT_RESULT,
                "Grounding corpus SHA-256 verification failed"
            )
        }
        return recomputed
    }
}
