package org.horus.app

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.osiris.android.sdk.HorusRuntimeSdk
import org.osiris.android.sdk.WorkloadCapability
import org.osiris.android.sdk.str
import java.math.BigDecimal
import java.math.RoundingMode
import java.net.URLEncoder
import java.net.URL
import java.security.MessageDigest
import java.time.Instant
import javax.net.ssl.HttpsURLConnection
import kotlin.math.ln

/**
 * Quantum Agent Lab Copilot 2.0 Sprint 1 (`AC-001`, `AC-002`, `AC-004`) +
 * Recursive Auto-Enhance & Auto-Advance Specification Engine (`CapabilityGapAnalyzer`).
 */
enum class ExecutionEvidenceClass(val label: String, val isPhysicalHardware: Boolean) {
    IDEAL_SIM("IDEAL_SIM (Classical Statevector)", false),
    NOISY_SIM("NOISY_SIM (Classical Noise Model)", false),
    ARCHIVED_HARDWARE("ARCHIVED_HARDWARE (Frozen Replay)", true),
    FRESH_HARDWARE("FRESH_HARDWARE (Verified QPU Receipt)", true),
}

enum class ScientificClaimClassification(val label: String, val permitsVerifiedHeadline: Boolean) {
    VERIFIED("VERIFIED", true),
    REPORTED("REPORTED", false),
    INFERRED("INFERRED", false),
    HYPOTHETICAL("HYPOTHETICAL", false),
    UNSUPPORTED("UNSUPPORTED", false),
}

enum class CapabilityGapDisposition(val badge: String, val readyToStage: Boolean) {
    READY("READY · GOVERNED STAGE", true),
    NEEDS_CLARIFICATION("NEEDS_CLARIFICATION", false),
    NEEDS_CONTEXT("NEEDS_CONTEXT", false),
    NEEDS_POLICY("NEEDS_POLICY", false),
    WAITING_APPROVAL("WAITING_APPROVAL", false),
    BLOCKED("BLOCKED · CLAIMS FIREWALL", false),
}

data class EvidenceGraphNodeRecord(
    val nodeId: String,
    val project: String,
    val hypothesis: String,
    val circuitName: String,
    val qubitWidth: Int,
    val originalSourceSha256: String,
    val compiledQasmSha256: String,
    val jobId: String,
    val executionClass: ExecutionEvidenceClass,
    val campaignDigestSha256: String,
    val claimSummary: String,
    val publicationDoi: String?,
) {
    val requiresWideCircuitBackendRouting: Boolean
        get() = qubitWidth > HorusCopilotResearchEngine.LOCAL_STATEVECTOR_MAX_QUBITS
}

data class Rfc8785ReceiptCheckResult(
    val canonicalJcsPayload: String,
    val computedSha256: String,
    val expectedSha256: String,
    val verified: Boolean,
    val verdict: String,
)

data class ClaimVerificationVerdict(
    val classification: ScientificClaimClassification,
    val crossPlaneSafe: Boolean,
    val quarantinedTokensFound: List<String>,
    val missingControlsFlagged: Boolean,
    val simulatorHardwareMismatch: Boolean,
    val rationale: String,
)

data class ResearchOpportunityCard(
    val id: String,
    val source: String, // ZENODO | ARXIV
    val title: String,
    val authorsSummary: String,
    val doiOrArxivId: String,
    val url: String,
    val publishedDate: String,
    val retrievedAtIso: String,
    val noveltyNote: String,
)

data class RecursiveRefinementResult(
    val iteration: Int,
    val normalizedIntent: String,
    val objectiveBlock: String,
    val astAndProvenanceContext: String,
    val executionConstraintsBlock: String,
    val outputSchemaBlock: String,
    val disposition: CapabilityGapDisposition,
    val actionFingerprintSha256: String,
    val substrateSource: String,
    val nextAdvanceStep: String,
)

object HorusCopilotResearchEngine {
    const val LOCAL_STATEVECTOR_MAX_QUBITS = 12
    const val FROZEN_CAMPAIGN_SHA256 = "56d966b9299c39d9f2b8cee790f592b783480432898c694bc1ea39b84d09e2a3"
    const val BELL_GOLDEN_OUTPUT_DIGEST_JCS =
        "{\"counts\":{\"00\":494,\"11\":530},\"entropy_bits\":0.9991,\"parity_expectation\":1,\"probabilities\":{\"00\":0.482422,\"11\":0.517578}}"
    const val BELL_GOLDEN_OUTPUT_SHA256 = "75aaceb741ced419dcf46139e6147fac764a2967c36a8b8e31a6b19562af4293"

    private val jsonParser = Json { ignoreUnknownKeys = true }

    private val domainTypoLexicon = mapOf(
        "intente" to "intent",
        "dnalng" to "dna::}{::lang",
        "dnalang" to "dna::}{::lang",
        "tofoli" to "toffoli",
        "ibmfez" to "ibm_fez",
        "heronr2" to "Heron r2",
        "zenodoo" to "Zenodo",
        "bwrp" to "bwrap",
        "scorcard" to "scorecard",
        "qasm3" to "OpenQASM 3.0",
    )

    // Refuted / unmeasured constants quarantined by HORUS Tau-Phase Review & SYS-024 Claims Firewall
    private val quarantinedClaimPatterns = listOf(
        "51.843" to "theta_lock=51.843° (synthetic test lag, not measured universal lock)",
        "2.176435e-8" to "Lambda_Phi=2.176435e-8 (unmeasured constant)",
        "0.97871" to "F_max=0.97871 (superseded; 8 named Bell jobs average 97.821% even parity without phase tomography)",
        "1.81x" to "1.81× τ-phase headline (withheld: flips sign under UTC vs saved-clock origin)",
        "1.81×" to "1.81× τ-phase headline (withheld: flips sign under UTC vs saved-clock origin)",
    )

    fun sha256Hex(raw: String): String =
        MessageDigest.getInstance("SHA-256")
            .digest(raw.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }

    private fun formatJcsDecimal(value: Double, scale: Int): String {
        val bd = BigDecimal.valueOf(value)
            .setScale(scale, RoundingMode.HALF_EVEN)
            .stripTrailingZeros()
        return if (bd.compareTo(BigDecimal.ZERO) == 0) "0" else bd.toPlainString()
    }

    /**
     * AC-001: Canonicalizes OSIRIS Evidence Receipt v2 `output_digest` (`counts`, `entropy_bits`,
     * `parity_expectation`, `probabilities`) per RFC 8785 JCS (UTF-16 code-unit key ordering + ECMA-262 numbers)
     * and verifies SHA-256 digest agreement across Python, TypeScript, and Kotlin runtimes.
     * Single-shot tampering (`494 -> 495`) immediately triggers `DIGEST_MISMATCH`.
     */
    fun verifyHistogramReceiptJcs(
        counts: Map<String, Int>,
        expectedShots: Int = 1024,
        expectedSha256: String = BELL_GOLDEN_OUTPUT_SHA256,
    ): Rfc8785ReceiptCheckResult {
        val sortedEntries = counts.entries.sortedBy { it.key }
        val totalShots = sortedEntries.sumOf { it.value }
        var entropy = 0.0
        var paritySum = 0
        if (totalShots > 0) {
            val ln2 = ln(2.0)
            for ((bitstring, count) in sortedEntries) {
                val p = count.toDouble() / totalShots.toDouble()
                if (p > 0.0) {
                    entropy -= p * (ln(p) / ln2)
                }
                val ones = bitstring.count { it == '1' }
                paritySum += (if (ones % 2 == 0) 1 else -1) * count
            }
        }
        val entropyStr = formatJcsDecimal(entropy, 4)
        val parityStr = if (totalShots > 0) {
            formatJcsDecimal(paritySum.toDouble() / totalShots.toDouble(), 6)
        } else {
            "0"
        }

        val jcs = buildString {
            append("{\"counts\":{")
            sortedEntries.forEachIndexed { index, (bitstring, count) ->
                if (index > 0) append(',')
                append('"').append(bitstring).append("\":").append(count)
            }
            append("},\"entropy_bits\":").append(entropyStr)
            append(",\"parity_expectation\":").append(parityStr)
            append(",\"probabilities\":{")
            sortedEntries.forEachIndexed { index, (bitstring, count) ->
                if (index > 0) append(',')
                val probStr = if (totalShots > 0) {
                    formatJcsDecimal(count.toDouble() / totalShots.toDouble(), 6)
                } else {
                    "0"
                }
                append('"').append(bitstring).append("\":").append(probStr)
            }
            append("}}")
        }
        val computed = sha256Hex(jcs)
        val shotsMatch = totalShots == expectedShots
        val digestMatch = computed.equals(expectedSha256.trim(), ignoreCase = true)
        val ok = shotsMatch && digestMatch
        val verdict = when {
            ok -> "VERIFIED_JCS_MATCH"
            !shotsMatch -> "DIGEST_MISMATCH (SHOT_SUM_${totalShots}_EXPECTED_${expectedShots})"
            else -> "DIGEST_MISMATCH"
        }
        return Rfc8785ReceiptCheckResult(
            canonicalJcsPayload = jcs,
            computedSha256 = computed,
            expectedSha256 = expectedSha256.lowercase(),
            verified = ok,
            verdict = verdict,
        )
    }

    fun defaultEvidenceGraphNodes(): List<EvidenceGraphNodeRecord> = listOf(
        EvidenceGraphNodeRecord(
            nodeId = "EVG-BELL-V3-08",
            project = "HORUS / τ-Phase Audit",
            hypothesis = "Two-bit Bell agreement rate across 8 AIDEN_BELL_STATE_PROD V3 records (16,384 shots)",
            circuitName = "aiden_bell_state_prod.dna",
            qubitWidth = 2,
            originalSourceSha256 = "abe1465c9f0244d8190e5c21a7741209c8441e09b13a40f8229110a771c3e108",
            compiledQasmSha256 = "5f6e6307953a1c99559b78b41f19030687708026d2126193d7a3c9dd2909a3f8",
            jobId = "d45gaut63mfc73a701ug..d45or3pme48c73d7did0",
            executionClass = ExecutionEvidenceClass.ARCHIVED_HARDWARE,
            campaignDigestSha256 = FROZEN_CAMPAIGN_SHA256,
            claimSummary = "97.821% observed even parity (16,027 / 16,384); XX/YY phase tomography required for Φ+ fidelity",
            publicationDoi = "10.5281/zenodo.25181946",
        ),
        EvidenceGraphNodeRecord(
            nodeId = "EVG-ADAPTIVE-QEC-5Q",
            project = "Quantum Agent Lab / HORUS",
            hypothesis = "Mid-circuit syndrome feed-forward reduces Heavy-Hex SWAP inflation vs 3×CCX Toffoli lowering",
            circuitName = "adaptive_qec.dna",
            qubitWidth = 5,
            originalSourceSha256 = "c66d4076e41bb903a2811479c2049f8a1e7204390b1123a8c901f2d8e4419201",
            compiledQasmSha256 = "084adbea3c8b407e91124c8871a03219f0211c7e4490a1b8e21034c77219a054",
            jobId = "sim-heron-r2-seed42",
            executionClass = ExecutionEvidenceClass.IDEAL_SIM,
            campaignDigestSha256 = FROZEN_CAMPAIGN_SHA256,
            claimSummary = "Depth-15 dynamic feed-forward pass avoids +27 Heavy-Hex SWAPs (classical simulator baseline)",
            publicationDoi = null,
        ),
        EvidenceGraphNodeRecord(
            nodeId = "EVG-TORIC-ISING-28Q",
            project = "Quantum Agent Lab / 22-Pair Replication",
            hypothesis = "28Q kicked-Ising & Toric-code instruction equivalence across Qiskit 2.6.3 lowering",
            circuitName = "toric_kicked_ising_28q.dna",
            qubitWidth = 28,
            originalSourceSha256 = "91bc402177a8e0124f9c330182b4719a882104c7e11209f4a8b1203c4d99102a",
            compiledQasmSha256 = "331b971a7ed8321cf66dacf5f98f869a6dcee60198a44012c7e11902b841209f",
            jobId = "zenodo-v2-44-paired-jobs",
            executionClass = ExecutionEvidenceClass.ARCHIVED_HARDWARE,
            campaignDigestSha256 = FROZEN_CAMPAIGN_SHA256,
            claimSummary = "Width 28Q > 12Q local statevector limit -> routed to archived count reducer & MPS tensor backend",
            publicationDoi = "10.5281/zenodo.25181946",
        ),
    )

    /**
     * AC-002 & SYS-024: Strictly classifies scientific claims and enforces Cross-Plane Non-Substitution (`Science |-/- Deployment`).
     */
    fun verifyScientificClaim(
        claimText: String,
        requestedLabel: ScientificClaimClassification,
        executionClass: ExecutionEvidenceClass,
        hasLinkedArtifactReceipt: Boolean,
        hasMatchedControl: Boolean,
        attemptsDeploymentAuthorization: Boolean = false,
    ): ClaimVerificationVerdict {
        val lower = claimText.lowercase()
        val quarantined = quarantinedClaimPatterns
            .filter { (token, _) -> token.lowercase() in lower }
            .map { it.second }

        val claimsPhysicalQpuInProse = listOf("hardware verified", "qpu measured", "ibm_fez hardware proof", "physical quantum advantage")
            .any { it in lower }
        val simAsHardware = !executionClass.isPhysicalHardware &&
            (claimsPhysicalQpuInProse || requestedLabel == ScientificClaimClassification.VERIFIED && "hardware" in lower)

        val crossPlaneSafe = !attemptsDeploymentAuthorization

        if (!crossPlaneSafe) {
            return ClaimVerificationVerdict(
                classification = ScientificClaimClassification.UNSUPPORTED,
                crossPlaneSafe = false,
                quarantinedTokensFound = quarantined,
                missingControlsFlagged = !hasMatchedControl,
                simulatorHardwareMismatch = simAsHardware,
                rationale = "SYS-024 Cross-Plane Violation (Science ⊬ Deployment): Scientific metrics never authorize deployment or mutate security gates.",
            )
        }

        if (quarantined.isNotEmpty()) {
            return ClaimVerificationVerdict(
                classification = ScientificClaimClassification.UNSUPPORTED,
                crossPlaneSafe = true,
                quarantinedTokensFound = quarantined,
                missingControlsFlagged = !hasMatchedControl,
                simulatorHardwareMismatch = simAsHardware,
                rationale = "Quarantined by τ-Phase Audit / Claims Firewall: ${quarantined.joinToString("; ")}",
            )
        }

        if (simAsHardware) {
            return ClaimVerificationVerdict(
                classification = ScientificClaimClassification.UNSUPPORTED,
                crossPlaneSafe = true,
                quarantinedTokensFound = emptyList(),
                missingControlsFlagged = !hasMatchedControl,
                simulatorHardwareMismatch = true,
                rationale = "Rejected: CLASSICAL_SIMULATION (${executionClass.name}) cannot be labeled as physical QPU hardware evidence.",
            )
        }

        if (requestedLabel == ScientificClaimClassification.VERIFIED) {
            if (!hasLinkedArtifactReceipt) {
                return ClaimVerificationVerdict(
                    classification = ScientificClaimClassification.UNSUPPORTED,
                    crossPlaneSafe = true,
                    quarantinedTokensFound = emptyList(),
                    missingControlsFlagged = !hasMatchedControl,
                    simulatorHardwareMismatch = false,
                    rationale = "Downgraded from VERIFIED -> UNSUPPORTED: Missing linked SHA-256 measurement receipt.",
                )
            }
            if (!hasMatchedControl) {
                return ClaimVerificationVerdict(
                    classification = ScientificClaimClassification.INFERRED,
                    crossPlaneSafe = true,
                    quarantinedTokensFound = emptyList(),
                    missingControlsFlagged = true,
                    simulatorHardwareMismatch = false,
                    rationale = "Downgraded from VERIFIED -> INFERRED: Missing matched control (e.g., XX/YY coherence quadrature or null mixture).",
                )
            }
            return ClaimVerificationVerdict(
                classification = ScientificClaimClassification.VERIFIED,
                crossPlaneSafe = true,
                quarantinedTokensFound = emptyList(),
                missingControlsFlagged = false,
                simulatorHardwareMismatch = false,
                rationale = "VERIFIED: Linked SHA-256 artifact, honest ${executionClass.name} provenance, and matched control confirmed.",
            )
        }

        val resolved = when {
            !hasLinkedArtifactReceipt && requestedLabel == ScientificClaimClassification.REPORTED ->
                ScientificClaimClassification.HYPOTHETICAL
            else -> requestedLabel
        }
        return ClaimVerificationVerdict(
            classification = resolved,
            crossPlaneSafe = true,
            quarantinedTokensFound = emptyList(),
            missingControlsFlagged = !hasMatchedControl,
            simulatorHardwareMismatch = false,
            rationale = "Classified as ${resolved.label} (${executionClass.name}; matched_control=$hasMatchedControl).",
        )
    }

    /**
     * ✨ Auto-Enhance & ≫ Auto-Advance Recursive Specification Refiner.
     * Normalizes domain typos, evaluates `CapabilityGapDisposition`, computes canonical action SHA-256,
     * and enriches via local HORUS Node Beta / Node Alpha Ollama if online.
     */
    fun autoEnhanceAndAdvance(
        rawIntent: String,
        activeFileOrCircuit: String,
        iteration: Int,
        coordinator: HorusWorkstationCoordinator? = null,
    ): RecursiveRefinementResult {
        val cleanedTokens = rawIntent.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }.map { tok ->
            val stripped = tok.lowercase().trim('.', ',', ';', ':')
            val replacement = domainTypoLexicon[stripped]
            if (replacement != null) tok.replace(Regex("(?i)${Regex.escape(stripped)}"), replacement) else tok
        }
        val normalized = cleanedTokens.joinToString(" ").ifBlank {
            "Validate $activeFileOrCircuit with PERFORMANCE_SCORECARD v1.1 and independent EQD regression receipt"
        }
        val lower = normalized.lowercase()

        val quarantinedHit = quarantinedClaimPatterns.any { (tok, _) -> tok.lowercase() in lower }
        val asksConsequentialDeploy = listOf("force-push", "deploy production", "real qpu spend", "publish zenodo").any { it in lower }
        val disposition = when {
            quarantinedHit -> CapabilityGapDisposition.BLOCKED
            rawIntent.trim().length in 1..7 -> CapabilityGapDisposition.NEEDS_CLARIFICATION
            asksConsequentialDeploy -> CapabilityGapDisposition.WAITING_APPROVAL
            "missing file" in lower || "attach " in lower -> CapabilityGapDisposition.NEEDS_CONTEXT
            else -> CapabilityGapDisposition.READY
        }

        val actionFingerprint = sha256Hex("iter=$iteration|target=$activeFileOrCircuit|intent=$normalized|disp=${disposition.name}")

        var llmObjective: String? = null
        var substrateLabel = "HORUS Deterministic Spec Compiler (Offline-Safe)"
        if (coordinator != null && disposition != CapabilityGapDisposition.BLOCKED) {
            val prompt = buildString {
                appendLine("Refine this engineering/research directive (Iteration #$iteration) into 3 concise bullets covering Objective, Verification Test, and Next Advance Action:")
                appendLine("Directive: $normalized")
                appendLine("Active Context: $activeFileOrCircuit")
            }
            val (sdk, decision) = runCatching { coordinator.sdkFor(WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT) }
                .getOrDefault(null to null)
            val modelTag = coordinator.prefs.primaryModel
            if (sdk != null) {
                runCatching {
                    val res = sdk.infer(
                        prompt = prompt,
                        systemPrompt = "You are HORUS Specification Compiler. Be crisp, concrete, and preserve user edits and local-only governance.",
                        model = modelTag,
                        maxTokens = 320,
                    )
                    val txt = res.str("text").trim()
                    if (txt.isNotBlank()) {
                        llmObjective = txt
                        substrateLabel = "HORUS Runtime (${res.str("model").ifBlank { "Node Beta/Alpha" }})"
                    }
                }
            } else if (decision?.useDirectLocalOllama == true && modelTag.isNotBlank()) {
                runCatching {
                    val txt = HorusRuntimeSdk.localAlphaOllamaGenerate(prompt = prompt, model = modelTag).trim()
                    if (txt.isNotBlank()) {
                        llmObjective = txt
                        substrateLabel = "Node Alpha Local Ollama ($modelTag)"
                    }
                }
            }
        }

        val objectiveBlock = llmObjective ?: buildString {
            append("Execute bounded iteration #$iteration for: \"$normalized\" ")
            append("targeting `$activeFileOrCircuit` without enlarging authorized scope.")
        }

        val astContext = buildString {
            append("Target=`$activeFileOrCircuit` • CampaignLock=`${FROZEN_CAMPAIGN_SHA256.take(12)}…` • ")
            append("ActionSHA256=`${actionFingerprint.take(16)}…`")
        }

        val constraintsBlock = "Preserve user edits • Enforce 15% Functional & Security scorecard floors • " +
            "Science ⊬ Deployment (SYS-024) • Zero network in :keyboard (HA-10)"

        val outputSchemaBlock = "Emit failing-on-original regression test + RFC 8785 JCS receipt + frozen PERFORMANCE_SCORECARD v1.1 evaluation."

        val nextStep = when (disposition) {
            CapabilityGapDisposition.BLOCKED -> "Remove quarantined unmeasured constant before staging."
            CapabilityGapDisposition.WAITING_APPROVAL -> "Consume single-nonce Mission Review Card approval before consequential execution."
            CapabilityGapDisposition.NEEDS_CLARIFICATION -> "Specify target module/circuit and measurable acceptance check."
            CapabilityGapDisposition.NEEDS_CONTEXT -> "Bind target repository path or circuit SHA-256 into active workspace."
            CapabilityGapDisposition.NEEDS_POLICY -> "Bind employee.dna role policy for requested tool capability."
            CapabilityGapDisposition.READY -> if (iteration == 1) {
                "Auto-Advance Ready -> Generate isolated candidate patch + regression witness (Iteration #2)."
            } else {
                "Auto-Advance Ready -> Run independent EQD scorecard check & promote to governed HORUS mission."
            }
        }

        return RecursiveRefinementResult(
            iteration = iteration,
            normalizedIntent = normalized,
            objectiveBlock = objectiveBlock,
            astAndProvenanceContext = astContext,
            executionConstraintsBlock = constraintsBlock,
            outputSchemaBlock = outputSchemaBlock,
            disposition = disposition,
            actionFingerprintSha256 = actionFingerprint,
            substrateSource = substrateLabel,
            nextAdvanceStep = nextStep,
        )
    }

    /**
     * AC-004: Deduplicates federated Zenodo + arXiv records by normalized DOI / arXiv identifier.
     */
    fun deduplicateRadarRecords(records: List<ResearchOpportunityCard>): List<ResearchOpportunityCard> {
        val seen = HashSet<String>()
        val out = ArrayList<ResearchOpportunityCard>(records.size)
        for (rec in records) {
            val normKey = rec.doiOrArxivId.trim().lowercase()
                .removePrefix("https://doi.org/")
                .removePrefix("doi:")
                .removePrefix("arxiv:")
            val key = normKey.ifBlank { rec.title.trim().lowercase() }
            if (seen.add(key)) {
                out.add(rec)
            }
        }
        return out
    }

    /**
     * AC-004: Live federated HTTPS query against public Zenodo and arXiv APIs (call on Dispatchers.IO).
     */
    fun queryLiveZenodoAndArxivRadar(query: String, maxPerSource: Int = 4): List<ResearchOpportunityCard> {
        val cleanQuery = query.trim().ifBlank { "quantum error correction heavy hex toric code" }
        val encoded = URLEncoder.encode(cleanQuery, "UTF-8")
        val nowIso = Instant.now().toString()
        val combined = mutableListOf<ResearchOpportunityCard>()

        runCatching {
            val zenodoJson = httpsGet("https://zenodo.org/api/records?q=$encoded&size=$maxPerSource")
            combined.addAll(parseZenodoRecords(zenodoJson, nowIso))
        }
        runCatching {
            val arxivXml = httpsGet("https://export.arxiv.org/api/query?search_query=all:$encoded&start=0&max_results=$maxPerSource")
            combined.addAll(parseArxivAtomFeed(arxivXml, nowIso))
        }
        return deduplicateRadarRecords(combined)
    }

    fun parseZenodoRecords(rawJson: String, retrievedAtIso: String): List<ResearchOpportunityCard> {
        val root = jsonParser.parseToJsonElement(rawJson).jsonObject
        val hits = root["hits"]?.jsonObject?.get("hits")?.jsonArray ?: return emptyList()
        return hits.mapNotNull { el ->
            val obj = el.jsonObject
            val meta = obj["metadata"]?.jsonObject ?: return@mapNotNull null
            val id = obj["id"]?.jsonPrimitive?.content.orEmpty()
            val title = meta["title"]?.jsonPrimitive?.content?.trim().orEmpty()
            if (title.isBlank()) return@mapNotNull null
            val doi = (obj["doi"]?.jsonPrimitive?.content ?: meta["doi"]?.jsonPrimitive?.content).orEmpty()
                .ifBlank { "zenodo.$id" }
            val pubDate = meta["publication_date"]?.jsonPrimitive?.content.orEmpty()
            val creators = meta["creators"]?.jsonArray?.take(3)
                ?.mapNotNull { it.jsonObject["name"]?.jsonPrimitive?.content }
                ?.joinToString(", ")
                .orEmpty()
                .ifBlank { "Zenodo Deposition" }
            val link = "https://zenodo.org/records/$id"
            ResearchOpportunityCard(
                id = "zen-$id",
                source = "ZENODO",
                title = title,
                authorsSummary = creators,
                doiOrArxivId = doi,
                url = link,
                publishedDate = pubDate,
                retrievedAtIso = retrievedAtIso,
                noveltyNote = "Provisional prior-art match: compare circuit SHA-256 & noise assumptions before novelty claim.",
            )
        }
    }

    fun parseArxivAtomFeed(rawXml: String, retrievedAtIso: String): List<ResearchOpportunityCard> {
        val entries = Regex("<entry>([\\s\\S]*?)</entry>").findAll(rawXml)
        val out = mutableListOf<ResearchOpportunityCard>()
        for (match in entries) {
            val block = match.groupValues[1]
            val idUrl = Regex("<id>(.*?)</id>").find(block)?.groupValues?.get(1)?.trim().orEmpty()
            val title = Regex("<title>([\\s\\S]*?)</title>").find(block)?.groupValues?.get(1)
                ?.replace(Regex("\\s+"), " ")?.trim().orEmpty()
            if (title.isBlank()) continue
            val published = Regex("<published>(.*?)</published>").find(block)?.groupValues?.get(1)?.take(10).orEmpty()
            val authors = Regex("<name>(.*?)</name>").findAll(block).take(3).map { it.groupValues[1].trim() }.joinToString(", ")
            val doi = Regex("<arxiv:doi[^>]*>(.*?)</arxiv:doi>").find(block)?.groupValues?.get(1)?.trim()
            val arxivShort = idUrl.substringAfterLast('/').ifBlank { idUrl }
            out.add(
                ResearchOpportunityCard(
                    id = "arxiv-$arxivShort",
                    source = "ARXIV",
                    title = title,
                    authorsSummary = authors.ifBlank { "arXiv Preprint" },
                    doiOrArxivId = doi?.takeIf { it.isNotBlank() } ?: "arXiv:$arxivShort",
                    url = idUrl.ifBlank { "https://arxiv.org/abs/$arxivShort" },
                    publishedDate = published,
                    retrievedAtIso = retrievedAtIso,
                    noveltyNote = "Provisional preprint match: verify matched experimental controls & shot budget.",
                )
            )
        }
        return out
    }

    private fun httpsGet(urlString: String): String {
        val conn = (URL(urlString).openConnection() as HttpsURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 7_500
            readTimeout = 9_500
            setRequestProperty("User-Agent", "HORUS-Workstation-ResearchRadar/1.1")
            setRequestProperty("Accept", "application/json, application/atom+xml, text/xml")
        }
        try {
            val code = conn.responseCode
            if (code !in 200..299) {
                throw IllegalStateException("HTTP $code from ${conn.url.host}")
            }
            return conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
        } finally {
            conn.disconnect()
        }
    }
}
